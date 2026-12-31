"""Common-reference SLC stack, pair network and per-burst MintPy exchange.

All epochs are resampled to ONE selected reference geometry before any network
edge is formed. Independently coregistered pair grids are never mixed into a
time-series cube. Cross-subswath mosaicking is outside this module's boundary.
"""
from __future__ import annotations

from dataclasses import asdict, replace
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextvars import copy_context
from datetime import datetime, timezone
from pathlib import Path
from queue import Empty, Queue
import shutil
import threading
import time

import numpy as np

from . import __version__
from .coregistration import Mapping, mapping_geometry, match_bursts, validate_pair
from .errors import ProcessingError
from .geometry import RegularDEM, ecef_to_llh, rdr2geo
from .models import UPSTREAM_COMMIT
from .pipeline import (GEOMETRY_KEYS, VISIBILITY_KEYS, PairConfig, _dem_identity, _mmap, _signal_sources,
                       _tile_rows, _visibility, _atmospheric_inputs, build_pair_products,
                       load_mmap, prepare_swath, check_prepared_swath, process_pair, processing_capabilities,
                       _product_disk_bytes, _unwrap_work_disk_bytes)
from .acceptance import (processing_engine_fingerprint, processing_engine_session,
                         prepare_qualification, finalize_qualification)
from .storage import deduplicate_artifacts
from .esd_prior import (esd_prior_sha256, prior_for_pair, subset_esd_prior,
                        validate_esd_prior_scope)
from .temporal import build_closure_products
from .phase import interferogram
from .runtime import (Deadline, assert_inputs_unchanged, check_cancelled, close_memmaps,
                      input_fingerprints, managed_memmaps, reserve_output, sha256_file, write_json,
                      source_digest_session)
from .archive_safe_reader import record_archive_inputs, archive_verification_session
from .safe import read_burst
from .filtering import multilook


def _prepare_swaths(acquisitions, config, progress, cancelled):
    """Prepare local ZIPs with at most two concurrent bounded streams.

    Results remain in request order. Progress callbacks are delivered on the
    caller's thread, and the job's verification context is shared by value.
    """
    total = len(acquisitions)
    events, stop = Queue(), threading.Event()
    fractions = [0.0] * total

    def prepare(index, item):
        def report(event):
            if stop.is_set():
                raise ProcessingError('CANCELLED', 'SAFE preparation cancelled')
            check_cancelled(cancelled)
            events.put((index, event))
        report(dict(stage='safe_prepare', completed_items=0, total_items=1))
        result = prepare_swath(item['safe'], item.get('orbit'), config, progress=report)
        report(dict(stage='safe_prepare', completed_items=1, total_items=1))
        return result

    def drain():
        while True:
            try:
                index, event = events.get_nowait()
            except Empty:
                return
            done, count = event.get('completed_bytes'), event.get('total_bytes')
            if count:
                fractions[index] = min(0.99, done / count)
            elif event.get('completed_items') == 1:
                fractions[index] = 1.0
            if progress:
                progress({**event, 'acquisition_index': index, 'acquisition_total': total,
                          'workflow_fraction': 0.5 * sum(fractions) / total})

    workers = 2 if total > 1 and all(Path(a['safe']).suffix.lower() == '.zip' for a in acquisitions) else 1
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='safe-prepare') as pool:
        futures = [pool.submit(copy_context().run, prepare, i, item) for i, item in enumerate(acquisitions)]
        try:
            pending = set(futures)
            while pending:
                _, pending = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                drain()
                for future in futures:
                    if future.done() and future.exception() is not None:
                        future.result()
            drain()
            return [future.result() for future in futures]
        except BaseException:
            stop.set()
            for future in futures:
                future.cancel()
            raise


def _network(dates, pairs, connections):
    if pairs is None:
        if isinstance(connections,bool) or not isinstance(connections,int) or connections < 1:
            raise ProcessingError('NETWORK_CONNECTIONS','connections must be a positive integer')
        pairs=[(dates[i],dates[j]) for i in range(len(dates))
               for j in range(i+1,min(len(dates),i+connections+1))]
    edges=[]
    graph={date:set() for date in dates}
    for pair in pairs:
        if len(pair)!=2 or pair[0] not in graph or pair[1] not in graph or pair[0]>=pair[1]:
            raise ProcessingError('NETWORK_PAIR','Pairs must contain known chronological date pairs')
        edge=tuple(pair)
        if edge in edges:
            raise ProcessingError('NETWORK_DUPLICATE','Duplicate pair')
        edges.append(edge);graph[edge[0]].add(edge[1]);graph[edge[1]].add(edge[0])
    found={dates[0]};todo=[dates[0]]
    while todo:
        here=todo.pop()
        for other in graph[here]-found:
            found.add(other);todo.append(other)
    if len(found)!=len(dates):
        raise ProcessingError('NETWORK_DISCONNECTED','Every acquisition must be connected to the reference')
    return edges


@managed_memmaps
def _write_reference(reference, bursts, dem, directory, config, cancelled, windows=None, progress=None):
    records={}
    for burst_position,rb in enumerate(bursts):
        target=directory/f'burst_{rb.index:04d}'
        target.mkdir(parents=True)
        window = windows[rb.index]["storage_window"] if windows else [0,rb.lines,0,rb.samples]
        y0,y1,x0,x1 = window
        shape=(y1-y0,x1-x0)
        out={name:_mmap(target/(name+'.npy'),shape,dtype) for name,dtype in [
            ('slc','<c8'),('valid','|u1'),('geometric_phase','<f8'),('flattening_phase','<f8'),
            ('atmospheric_phase','<f8'),*[(key,'|u1') for key in VISIBILITY_KEYS],
            ('visibilityReason','<u2'),('localIncidenceAngle','<f4'),
            *[(name,'<f8' if name in {'latitude','longitude'} else '<f4') for name in GEOMETRY_KEYS]]}
        if config.retain_ecef:
            out['ecef']=_mmap(target/'ecef.npy',(*shape,3),'<f8',np.nan)
        tile=_tile_rows(config,rb.samples)
        for start in range(y0, y1, tile):
            check_cancelled(cancelled)
            stop=min(y1,start+tile)
            dest=slice(start-y0,stop-y0)
            if progress: progress({'stage':'reference_tile','burst':rb.index,
                'burst_position':burst_position,'burst_total':len(bursts),
                'completed_rows':start-y0,'total_rows':y1-y0})
            rows,cols=np.broadcast_arrays(np.arange(start,stop)[:,None],np.arange(x0,x1)[None,:])
            times=rb.sensing_start+rows*rb.azimuth_interval
            ranges=rb.starting_range+cols*rb.range_pixel_spacing
            xyz,valid=rdr2geo(reference.orbit,times,ranges,dem,cancelled=cancelled)
            signal,support=read_burst(rb,start,stop,col_start=x0,col_stop=x1)
            valid &= support
            if config.terrain_visibility:
                visibility=_visibility(reference.orbit,times,xyz,dem,config,cancelled)
                out['shadowMask'][dest]=visibility.shadow
                out['layoverMask'][dest]=visibility.layover
                out['visibilityUnknown'][dest]=visibility.unknown
                out['visibilityReason'][dest]=visibility.reason_codes
                out['localIncidenceAngle'][dest]=visibility.local_incidence_angle
                valid &= visibility.usable
            else:
                out['shadowMask'][dest]=0;out['layoverMask'][dest]=0
                out['visibilityUnknown'][dest]=1;out['visibilityReason'][dest]=0
                out['localIncidenceAngle'][dest]=np.nan
            # Identity reference geometry gives exactly zero relative baseline
            # and zero flatten phase, not a substituted secondary measurement.
            mapping=Mapping(rows,cols,xyz,times,ranges,times,ranges,rows,cols,valid,np.zeros(rows.shape))
            geo=mapping_geometry(reference,reference,mapping,cancelled=cancelled)
            out['slc'][dest]=np.where(valid,signal,0)
            out['valid'][dest]=valid
            if config.retain_ecef:
                out['ecef'][dest]=np.where(valid[...,None],xyz,np.nan)
            out['geometric_phase'][dest]=np.where(valid,0.,np.nan)
            out['flattening_phase'][dest]=np.where(valid,0.,np.nan)
            out['atmospheric_phase'][dest]=np.where(valid,0.,np.nan)
            for key in GEOMETRY_KEYS:
                out[key][dest]=np.where(valid,geo[key],np.nan)
        close_memmaps(out)
        records[rb.index]=target
    return records


@managed_memmaps
def _form_edge(a,b,geometry,output,config,*,cancelled=None,roi_window=None):
    """a,b have slc,valid,geometric_phase,bperp paths on common master grid."""
    source_a={key:load_mmap(path) for key,path in a.items()}
    source_b={key:load_mmap(path) for key,path in b.items()}
    geom={key:load_mmap(path) for key,path in geometry.items()}
    shape=source_a['slc'].shape
    if any(value.shape!=shape for value in (*source_a.values(),*source_b.values(),*geom.values())):
        raise ProcessingError('COMMON_GRID_MISMATCH','Coregistered epoch shapes disagree')
    membership=None
    if roi_window is not None:
        from .crop import storage_slices
        ys,xs=storage_slices(roi_window)
        membership=load_mmap(Path(geometry['latitude']).parent/'roi_mask.npy')[ys,xs]
        for group in (source_a,source_b,geom):
            for key in group:
                group[key]=group[key][ys,xs]
        shape=membership.shape
    output.mkdir(parents=True)
    out={name:_mmap(output/(name+'.npy'),shape,dtype) for name,dtype in [
        ('reference','<c8'),('secondary','<c8'),('valid','|u1'),('geometric_phase','<f8'),
        ('interferogram','<c8'),*[(key,'<f8' if key in {'latitude','longitude'} else '<f4') for key in GEOMETRY_KEYS]]}
    extra=tuple(key for key in ('flattening_phase','atmospheric_phase',*VISIBILITY_KEYS,
                                'visibilityReason','localIncidenceAngle') if key in source_a and key in source_b)
    for key in extra:
        dtype='|u1' if key in VISIBILITY_KEYS else '<u2' if key=='visibilityReason' else '<f8'
        out[key]=_mmap(output/(key+'.npy'),shape,dtype)
    tile=_tile_rows(config,shape[1],geometry=False)
    for start in range(0,shape[0],tile):
        check_cancelled(cancelled)
        stop=min(shape[0],start+tile)
        valid=np.asarray(source_a['valid'][start:stop],bool)&np.asarray(source_b['valid'][start:stop],bool)
        if membership is not None:
            valid &= membership[start:stop]!=0
        ref,sec=source_a['slc'][start:stop],source_b['slc'][start:stop]
        geometric=source_b['geometric_phase'][start:stop]-source_a['geometric_phase'][start:stop]
        flatten=(source_b.get('flattening_phase',source_b['geometric_phase'])[start:stop]
                 -source_a.get('flattening_phase',source_a['geometric_phase'])[start:stop])
        ifg,valid=interferogram(ref,sec,valid=valid,flatten_phase=flatten)
        out['reference'][start:stop]=np.where(valid,ref,0)
        out['secondary'][start:stop]=np.where(valid,sec,0)
        out['geometric_phase'][start:stop]=np.where(valid,geometric,np.nan)
        for key in extra:
            a_value,b_value=source_a[key][start:stop],source_b[key][start:stop]
            if key in VISIBILITY_KEYS or key=='visibilityReason':
                out[key][start:stop]=np.bitwise_or(a_value,b_value)
            elif key=='localIncidenceAngle':out[key][start:stop]=a_value
            else:out[key][start:stop]=np.where(valid,b_value-a_value,np.nan)
        out['valid'][start:stop]=valid
        out['interferogram'][start:stop]=ifg
        for key in GEOMETRY_KEYS:
            value=(source_b['bperp'][start:stop]-source_a['bperp'][start:stop]
                   if key=='bperp' else geom[key][start:stop])
            out[key][start:stop]=np.where(valid,value,np.nan)
    close_memmaps(out)


@managed_memmaps
def _write_ps_amplitude_dispersion(epoch_sources, dates, output_directory, looks, *,
                                   tile_rows=16, memory_limit_mb=1024, min_valid_fraction=0.5,
                                   cancelled=None):
    """Write real temporal SLC-amplitude dispersion on the looked radar grid."""
    if len(dates) < 4 or len(set(dates)) != len(dates):
        raise ProcessingError('PS_AMPLITUDE_EPOCHS','PS amplitude dispersion needs at least four unique epochs')
    if (isinstance(min_valid_fraction, (bool, np.bool_)) or not np.isfinite(min_valid_fraction)
            or not 0 < min_valid_fraction <= 1):
        raise ProcessingError('INVALID_VALID_FRACTION','Valid fraction must be in (0, 1]')
    azimuth_looks, range_looks = looks
    opened=[]
    try:
        shape=None
        for date in dates:
            check_cancelled(cancelled)
            source=epoch_sources[date]
            slc=np.load(source['slc'],mmap_mode='r',allow_pickle=False)
            valid=np.load(source['valid'],mmap_mode='r',allow_pickle=False)
            opened.extend((slc,valid))
            if slc.ndim!=2 or valid.shape!=slc.shape or not np.iscomplexobj(slc) or valid.dtype.kind not in 'bu':
                raise ProcessingError('PS_AMPLITUDE_INPUT','SLC amplitudes need aligned complex SLC and validity arrays')
            if shape is None: shape=slc.shape
            elif slc.shape!=shape: raise ProcessingError('PS_AMPLITUDE_GRID','All coregistered epoch SLCs must share one radar grid')
        out_shape=(shape[0]//azimuth_looks,shape[1]//range_looks)
        if min(out_shape)<1: raise ProcessingError('PS_AMPLITUDE_GRID','Looked amplitude grid is empty')
        root=Path(output_directory)
        root.mkdir(parents=True,exist_ok=False)
        write_json(root/'grid.json',{'schema_version':'isce2-s1-looked-grid/1',
            'policy':'drop_incomplete_bottom_and_right_cells',
            'input_shape':[int(shape[0]),int(shape[1])],
            'looked_shape':[int(out_shape[0]),int(out_shape[1])],
            'looks':[int(azimuth_looks),int(range_looks)],
            'dropped_bottom_pixels':int(shape[0]%azimuth_looks),
            'dropped_right_pixels':int(shape[1]%range_looks),
            'first_cell_center_offset_input_pixels':[(azimuth_looks-1)/2,(range_looks-1)/2],
            'minimum_valid_fraction':float(min_valid_fraction),
            'validity_contract':'same complete-cell footprint and minimum valid fraction as IFG/coherence/geometry'})
        dispersion=np.lib.format.open_memmap(root/'amplitude_dispersion.npy',mode='w+',dtype='<f4',shape=out_shape)
        support=np.lib.format.open_memmap(root/'epoch_count.npy',mode='w+',dtype='<u2',shape=out_shape)
        arrays={'amplitude_dispersion':dispersion,'epoch_count':support}
        max_rows=max(1,(memory_limit_mb*1024**2)//max(1,len(dates)*shape[1]*16))
        rows=max(1,min(tile_rows,max_rows))
        for start in range(0,out_shape[0],rows):
            check_cancelled(cancelled)
            stop=min(out_shape[0],start+rows)
            block_shape=(len(dates),stop-start,out_shape[1])
            amplitude=np.full(block_shape,np.nan,dtype=np.float32)
            r0,r1=start*azimuth_looks,stop*azimuth_looks
            colstop=out_shape[1]*range_looks
            for index,date in enumerate(dates):
                check_cancelled(cancelled)
                source=epoch_sources[date]
                slc=np.load(source['slc'],mmap_mode='r',allow_pickle=False)
                valid=np.load(source['valid'],mmap_mode='r',allow_pickle=False)
                values=np.asarray(slc[r0:r1,:colstop],dtype=np.complex64).reshape(stop-start,azimuth_looks,out_shape[1],range_looks)
                mask=np.asarray(valid[r0:r1,:colstop],dtype=bool).reshape(stop-start,azimuth_looks,out_shape[1],range_looks)
                count=mask.sum(axis=(1,3))
                total=np.where(mask,np.abs(values),0.).sum(axis=(1,3),dtype=np.float64)
                required=np.ceil(azimuth_looks*range_looks*min_valid_fraction)
                amplitude[index]=np.where(count>=required,total/np.maximum(count,1),np.nan)
                close_memmaps((slc,valid))
            finite=np.isfinite(amplitude)
            count=finite.sum(axis=0).astype(np.uint16)
            mean=np.where(count>0,np.nansum(amplitude,axis=0)/np.maximum(count,1),np.nan)
            residual=np.where(finite,amplitude-mean[None,:,:],0.)
            variance=np.sum(residual*residual,axis=0,dtype=np.float64)/np.maximum(count,1)
            values=np.sqrt(np.maximum(variance,0.))/mean
            dispersion[start:stop]=np.where((count>=3)&np.isfinite(values)&(mean>0),values,np.nan)
            support[start:stop]=count
        dispersion.flush();support.flush()
        paths={name:str(root/(name+'.npy')) for name in arrays}
        close_memmaps(arrays)
        return paths
    finally:
        close_memmaps(opened)


@managed_memmaps
def _look_reference_geometry(source,config,*,diagnostic_sources=None,cancelled=None,roi_window=None):
    source=Path(source)
    target=source/'looked_geometry'
    target.mkdir()
    mask=load_mmap(source/('roi_mask.npy' if roi_window else 'valid.npy'))
    keys=tuple(key for key in GEOMETRY_KEYS if key!='bperp')
    inputs={key:load_mmap(source/(key+'.npy')) for key in keys}
    ay,rx=config.looks
    if roi_window is not None:
        from .crop import storage_slices
        ys,xs=storage_slices(roi_window)
        mask=mask[ys,xs]
        inputs={k:v[ys,xs] for k,v in inputs.items()}
    shape=(mask.shape[0]//ay,mask.shape[1]//rx)
    out={key:_mmap(target/(key+'.npy'),shape,'<f8' if key in {'latitude','longitude'} else '<f4') for key in keys}
    diagnostics={}
    for key in (*VISIBILITY_KEYS,'visibilityReason'):
        paths=([product[key] for product in diagnostic_sources if key in product] if diagnostic_sources
               else [source/(key+'.npy')] if (source/(key+'.npy')).is_file() else [])
        if paths:
            diagnostics[key]=[load_mmap(path) for path in paths]
            dtype='?' if key in {'shadowMask','layoverMask'} else '<u2' if key=='visibilityReason' else '|u1'
            out[key]=_mmap(target/(key+'.npy'),shape,dtype)
    tile=max(ay,(_tile_rows(config,mask.shape[1],geometry=False)//ay)*ay)
    for start in range(0,shape[0]*ay,tile):
        check_cancelled(cancelled)
        stop=min(shape[0]*ay,start+tile)
        valid=np.asarray(mask[start:stop],bool)
        for key in keys:
            array=inputs[key][start:stop]
            if key=='azimuthAngle':
                vector,good,_=multilook(np.exp(1j*np.deg2rad(array)),config.looks,valid=valid,
                    min_valid_fraction=config.minimum_valid_fraction)
                result=np.rad2deg(np.angle(vector))
            else:
                result,good,_=multilook(array,config.looks,valid=valid,
                    min_valid_fraction=config.minimum_valid_fraction)
            out[key][start//ay:stop//ay]=np.where(good,result,np.nan)
        dst=slice(start//ay,stop//ay)
        for key,sources in diagnostics.items():
            combined=np.zeros((stop//ay-start//ay,shape[1]),dtype=np.uint16 if key=='visibilityReason' else np.uint8)
            for array in sources:
                if diagnostic_sources:
                    block=array[dst]
                else:
                    block=np.asarray(array[start:stop,:shape[1]*rx]).reshape(-1,ay,shape[1],rx)
                    block=np.bitwise_or.reduce(np.bitwise_or.reduce(block,axis=3),axis=1)
                combined=np.bitwise_or(combined,block.astype(combined.dtype))
            out[key][dst]=combined
    return {key:target/(key+'.npy') for key in out}


@source_digest_session()
@archive_verification_session()
@processing_engine_session()
@managed_memmaps
def process_stack(acquisitions, dem, output_directory, *, reference_date=None,
                  pairs=None, connections=2, config=None, export_mintpy=False,
                  export_ps_candidates=False, ps_only=False,
                  atmospheric_files=None, qualification_policy=None, qualification_evidence=None,
                  qualification_request=None, pixel_roi=None, publish_coreg=False,
                  retain_coreg_geometry=False, coreg_checkpoint=None, coreg_source=None,
                  progress=None, cancelled=None, _prepared_by_date=None):
    """Process explicit local {safe, orbit?} acquisitions into a shared stack.

    A separate export bundle is produced for each reference burst. The caller
    can pass it to a compatible SBAS engine. Classic StaMPS still needs a host
    adapter for its native inputs; SLC arrays here are the actual shared stack.
    """
    config=PairConfig() if config is None else config
    config.validate()
    automatic_esd = config.coregistration == 'esd' and config.esd_prior is None and config.esd_prior_mode == 'auto'
    if pixel_roi is not None:
        from .pixel_roi import normalize_roi, prepare_window
        pixel_roi=normalize_roi(pixel_roi)
    if type(ps_only) is not bool:
        raise ProcessingError('CONFIG_INVALID','ps_only must be boolean')
    if ps_only and (export_mintpy or export_ps_candidates):
        raise ProcessingError('PS_ONLY_EXPORT_CONFLICT',
            'common-reference PS preparation cannot export SBAS or network PS-candidate products')
    if export_mintpy and not config.unwrap:
        raise ProcessingError('UNWRAPPING_REQUIRED','MintPy inputs require explicit successful phase unwrapping')
    if not isinstance(acquisitions,(list,tuple)) or len(acquisitions)<2:
        raise ProcessingError('STACK_TOO_SMALL','Supply at least two explicit acquisitions')
    by_date={}
    prepared_lookup = (None if _prepared_by_date is None else
                       {id(source): sw for source, sw in _prepared_by_date.values()})
    for item in acquisitions:
        if not isinstance(item,dict) or 'safe' not in item or set(item)-{'safe','orbit'}:
            raise ProcessingError('ACQUISITION_INPUT','Each acquisition has safe and optional orbit paths')
    prepared = (_prepare_swaths(acquisitions, config, progress, cancelled)
                if prepared_lookup is None else None)
    for index,item in enumerate(acquisitions):
        if prepared_lookup is None:
            swath=prepared[index]
        else:
            swath=prepared_lookup.get(id(item))
            if swath is None:
                raise ProcessingError('PREPARED_SWATH_MISMATCH', 'Missing prepared acquisition')
            check_prepared_swath(swath,item['safe'],config)
        date=swath.acquisition_id[:8]
        if date in by_date:
            raise ProcessingError('DATE_DUPLICATE','Assemble same-date slices before stack processing')
        by_date[date]=(item,swath)
    # Register source hashes once in this scene's digest session. The later
    # manifest inventory reuses them after checking the source identity.
    source_files = []
    for item, swath in by_date.values():
        source_files.extend(_signal_sources(swath))
        if item.get('orbit'):
            source_files.append(item['orbit'])
    def source_progress(done, total):
        if progress:
            progress({'stage':'safe_source_verify', 'completed_bytes':done, 'total_bytes':total,
                      'workflow_fraction':0.5 + 0.5 * done / total if total else 1.0})
    input_fingerprints(source_files, cancelled=cancelled, register_sources=True,
                       progress=source_progress if progress else None)
    dem_path=Path(dem) if isinstance(dem,(str,Path)) else None
    def dem_progress(done, total):
        if progress:
            progress({'stage':'dem_verify','completed_bytes':done,'total_bytes':total,
                      'workflow_fraction':0.8 * done / total if total else 0.8})
    if dem_path:
        input_fingerprints([dem_path], cancelled=cancelled, register_sources=True,
                           progress=dem_progress if progress else None)
    if progress:
        progress({'stage':'dem_prepare','completed_items':0,'total_items':1,
                  'workflow_fraction':0.8 if dem_path else 0.0})
    terrain=RegularDEM.load(dem_path) if dem_path else dem
    if not isinstance(terrain,RegularDEM):
        raise ProcessingError('DEM_TYPE','Supply a RegularDEM or a DEM file')
    if progress:
        progress({'stage':'dem_prepare','completed_items':1,'total_items':1,'workflow_fraction':1.0})
    dates=sorted(by_date)
    acquisition_instants_utc={date:by_date[date][1].acquisition_instant_utc for date in dates}
    if any(value is None for value in acquisition_instants_utc.values()):
        raise ProcessingError('TIME_CONTRACT_MISSING','SAFE acquisition instants must be retained from the source annotations')
    deadline=Deadline(cancelled,config.timeout_seconds)
    _,atmosphere_paths=_atmospheric_inputs(atmospheric_files,dates,deadline)
    if reference_date is None:
        reference_date=dates[0]
    if reference_date not in by_date:
        raise ProcessingError('REFERENCE_DATE','Reference YYYYMMDD must be one of the acquisitions')
    ref_item,reference=by_date[reference_date]
    esd_priors={}
    parent_esd_prior=None
    expected_pairs=[(reference.acquisition_id,swath.acquisition_id)
                    for date,(_,swath) in by_date.items() if date!=reference_date]
    if config.coregistration=='esd' and config.esd_prior is not None:
        parent_esd_prior=validate_esd_prior_scope(config.esd_prior,expected_pairs)
        for date,(_,swath) in by_date.items():
            if date!=reference_date:
                esd_priors[date]=prior_for_pair(config.esd_prior,reference.acquisition_id,swath.acquisition_id,
                                                config.esd_maximum_shift)
    elif config.coregistration=='esd' and config.esd_prior_mode!='auto':
        raise ProcessingError('ESD_PRIOR_MISSING','ESD stacks require a declared prior or automatic prior mode')
    elif config.coregistration=='esd' and coreg_source is not None:
        raise ProcessingError('ESD_PRIOR_MISSING','Prepared coregistration requires its resolved prior')
    for date,(_,swath) in by_date.items():
        if date!=reference_date:
            validate_pair(reference,swath)
    requested_edges=_network(dates,pairs,connections)
    edges=[] if ps_only else requested_edges
    capabilities=processing_capabilities(config,atmospheric_files,
        cycle_count=0 if ps_only else len(edges)-len(dates)+1)
    if qualification_evidence is not None and qualification_policy is None:
        raise ProcessingError('QUALIFICATION_POLICY_MISSING','Evidence requires an independently supplied pre-run policy')
    qualification=(prepare_qualification(qualification_policy,capabilities) if qualification_policy is not None else None)
    if qualification_request is not None:
        if qualification is None:
            raise ProcessingError('QUALIFICATION_POLICY_MISSING','A frozen qualification request requires its policy file')
        identity=('schema_version','policy_id','policy_sha256','required_capabilities','scope')
        if any(qualification_request.get(key)!=qualification.get(key) for key in identity):
            raise ProcessingError('QUALIFICATION_POLICY_CHANGED','Policy bytes, scope or required capabilities changed after native preflight')
        qualification=qualification_request
    engine_identity=processing_engine_fingerprint()
    bursts=tuple(b for b in reference.bursts if config.selected_bursts is None or b.index in config.selected_bursts)
    if not bursts or (config.selected_bursts is not None and set(config.selected_bursts)!={b.index for b in bursts}):
        raise ProcessingError('BURST_SELECTION','Invalid common reference burst selection')
    paths=[Path(item['safe']) for item,_ in by_date.values()]
    paths += [Path(item['orbit']) for item,_ in by_date.values() if item.get('orbit')]
    if qualification_policy is not None:
        paths.append(Path(qualification_policy))
    if config.esd_prior:
        evidence_path=config.esd_prior['source'].get('evidence_path')
        if evidence_path:
            paths.append(Path(evidence_path))
    if dem_path:paths.append(dem_path)
    paths.extend(atmosphere_paths)
    dem_identity=_dem_identity(terrain)
    root=reserve_output(output_directory,paths)
    started=time.monotonic()
    record={'schema_version':'2.0','kind':'ISCE2_S1_COMMON_REFERENCE_STACK',
        'status':'IN_PROGRESS','engine':{'name':'isce2-s1','version':__version__,'upstream_commit':UPSTREAM_COMMIT},
        'reference_date':reference_date,'dates':dates,'pairs':[list(pair) for pair in edges],
        'date_axis_time_basis':'UTC_DATE','acquisition_time_basis':'UTC_INSTANT',
        'acquisition_instants_utc':acquisition_instants_utc,
        'network':({'mode':'common_reference_only','ifgram_pairs_generated':False,'cycle_count':0}
                   if ps_only else {'mode':'network','connected':True,'cycle_count':len(edges)-len(dates)+1}),
        'scientific_readiness':'NOT_VALIDATED','scientific_acceptance':False,'config':asdict(config),
        'started_utc':datetime.now(timezone.utc).isoformat(),'engine_fingerprint':engine_identity,
        'qualification_request':qualification,'required_capabilities':capabilities,
        'dem':dem_identity,'coregistered':{},'bursts':{},'exports':{},'ps_candidate_sources':{},
        'esd_prior_parent':(None if parent_esd_prior is None else {
            'scope':'complete_reference_stack','sha256':esd_prior_sha256(parent_esd_prior),
            'pair_count':len(parent_esd_prior['pairs']),'table':parent_esd_prior}),
        'esd_priors':esd_priors,'esd_preflight':{},
        'atmosphere':{'applied':atmospheric_files is not None,
                      'reference_model':'epoch delay differences relative to common master'},
        'terrain_visibility':{'applied':config.terrain_visibility,'unknown_is_excluded':config.terrain_visibility},
        'phase_convention':'earlier_times_conjugate_later; geometric_and_atmospheric_differences_subtracted_once',
        'temporal_closure':{},
        'limitations':['Use process_scene_stack for combined burst/swath geographic products',
                       'Pairwise overlap ESD to reference is not full ISCE2 topsStack NESD',
                       'Unwrapped component gauge/temporal closure remain downstream validation gates']}
    def emit(event):
        check_cancelled(deadline)
        if progress:progress(event)
    try:
        write_json(root/'manifest.json',record)
        files=[]
        for item,swath in by_date.values():
            files.extend(_signal_sources(swath))
            if item.get('orbit'):files.append(item['orbit'])
        if dem_path:files.append(dem_path)
        if qualification_policy is not None:files.append(Path(qualification_policy))
        if config.esd_prior and config.esd_prior['source'].get('evidence_path'):
            files.append(Path(config.esd_prior['source']['evidence_path']))
        files.extend(atmosphere_paths)
        record_archive_inputs(record, (sw for _, sw in by_date.values()), deadline)
        record['inputs']=input_fingerprints(files,cancelled=deadline,register_sources=True)
        if parent_esd_prior is not None:
            evidence_path=parent_esd_prior['source'].get('evidence_path')
            if evidence_path:
                resolved_evidence=Path(evidence_path).resolve(strict=True)
                evidence=next((item for item in record['inputs']
                    if Path(item['path']).resolve()==resolved_evidence),None)
                if evidence is None:
                    raise ProcessingError('ESD_PRIOR_EVIDENCE_MISSING',
                        'Full parent ESD prior evidence was not included in the input inventory')
                record['esd_prior_parent']['evidence']={'path':evidence['path'],'bytes':evidence['size'],'sha256':evidence['sha256']}
        # In PS-only mode retain the common-reference SLC/geometric inputs but
        # skip network IFGs, looked products, closure and unwrap work arrays.
        crop_plans={}
        # Imported checkpoints retain their original storage contract.
        if pixel_roi is not None and coreg_source is None:
            from .crop import plan_window
            for index,burst in enumerate(bursts):
                emit({'stage':'roi_plan','burst':burst.index,'completed':index,'total':len(bursts)})
                crop_plans[burst.index]=plan_window(reference,burst,terrain,pixel_roi,
                    (1,1) if ps_only and not retain_coreg_geometry else config.looks,_tile_rows(config,burst.samples),
                    cancelled=deadline,progress=lambda done,total,b=burst,i=index: emit({
                        'stage':'roi_plan','burst':b.index,'burst_position':i,'burst_total':len(bursts),
                        'completed_rows':done,'total_rows':total}))
        if config.coregistration=='esd' and parent_esd_prior is None:
            from .esd_auto_prior import make_prior
            windows={i:p['storage_window'] for i,p in crop_plans.items()}
            secondaries=[(date,sw) for date,(_,sw) in by_date.items() if date!=reference_date]
            matches_by_date={date:match_bursts(reference,sw,terrain,selected=config.selected_bursts,
                                               cancelled=deadline) for date,sw in secondaries}
            generated=make_prior(reference,secondaries,matches_by_date,terrain,config,windows,
                                 root/'esd-amplitude-evidence.json',roi=pixel_roi,cancelled=deadline,progress=emit)
            parent_esd_prior=validate_esd_prior_scope(generated,expected_pairs)
            config=replace(config,esd_prior=parent_esd_prior)
            for date,sw in secondaries:
                esd_priors[date]=prior_for_pair(parent_esd_prior,reference.acquisition_id,
                                               sw.acquisition_id,config.esd_maximum_shift)
            record['config']=asdict(config)
            record['esd_priors']=esd_priors
            record['esd_prior_parent']={'scope':'complete_reference_stack',
                'sha256':esd_prior_sha256(parent_esd_prior),'pair_count':len(parent_esd_prior['pairs']),
                'table':parent_esd_prior}
            evidence=input_fingerprints([parent_esd_prior['source']['evidence_path']],cancelled=deadline)[0]
            record['inputs'].append(evidence)
            record['inputs'].sort(key=lambda item:item['path'])
            record['esd_prior_parent']['evidence']={'path':evidence['path'],'bytes':evidence['size'],'sha256':evidence['sha256']}
            write_json(root/'manifest.json',record)
        def dimensions(b):
            if b.index not in crop_plans: return b.lines,b.samples
            y0,y1,x0,x1=crop_plans[b.index]['storage_window']
            return y1-y0,x1-x0
        pixels=sum(dimensions(b)[0]*dimensions(b)[1] for b in bursts)
        looked=sum((dimensions(b)[0]//config.looks[0])*(dimensions(b)[1]//config.looks[1]) for b in bursts)
        product_bytes=_product_disk_bytes(config)
        if ps_only:
            needed=pixels*(110+(80 if retain_coreg_geometry or coreg_source else 49)*(len(dates)-1))
        else:
            needed=(pixels*(102+118*(len(dates)-1+len(edges)))+
                    looked*(66*(len(dates)-1)+product_bytes*len(edges)+9*max(0,len(edges)-len(dates)+1)))
            needed+=max((_unwrap_work_disk_bytes(config,(dimensions(b)[0]//config.looks[0],dimensions(b)[1]//config.looks[1]))
                         for b in bursts),default=0)
        if export_mintpy:
            needed += looked*(16*len(edges)+64)
        if export_ps_candidates:
            needed += looked*6
        if pixel_roi is not None:
            needed+=pixels+512*len(bursts)
        if shutil.disk_usage(root).free < needed+64*1024**2:
            raise ProcessingError('DISK_BUDGET','Insufficient disk for the requested shared stack and edges')
        emit({'stage':'common_reference'})
        if retain_coreg_geometry:
            record['preparation_only']=True
        if coreg_source is not None:
            from .coreg_checkpoint import import_preparation
            imported=import_preparation(coreg_checkpoint,coreg_source,root,record,pixel_roi,deadline)
            reference_dirs={rb.index:root/'reference'/f'burst_{rb.index:04d}' for rb in bursts}
            record['coreg_source']=dict(coreg_source)
            record['esd_preflight']=imported.get('esd_preflight',{})
            record['esd_progress']=imported.get('esd_progress',{})
        else:
            reference_dirs=_write_reference(reference,bursts,terrain,root/'reference',config,deadline,crop_plans or None,emit)
        roi_windows={}
        if pixel_roi is not None:
            record['pixel_roi']=pixel_roi
            for burst in bursts:
                imported_plan=(imported.get('roi_windows',{}).get(str(burst.index),{})
                               if coreg_source is not None else {})
                if 'storage_window' in imported_plan:
                    if imported_plan['looks'] != list(config.looks) and not ps_only:
                        raise ProcessingError('COREG_SOURCE_MISMATCH','Prepared crop uses a different look lattice')
                    roi_windows[str(burst.index)]=imported_plan
                elif burst.index in crop_plans:
                    from .crop import write_crop_mask
                    roi_windows[str(burst.index)]=write_crop_mask(reference_dirs[burst.index],
                        pixel_roi,crop_plans[burst.index],cancelled=deadline)
                else:
                    roi_windows[str(burst.index)]=prepare_window(
                        reference_dirs[burst.index],pixel_roi,(1,1) if ps_only else config.looks,
                        _tile_rows(config,burst.samples,geometry=False),cancelled=deadline)
            record['roi_windows']=roi_windows
            write_json(root/'manifest.json',record)
        if publish_coreg:
            record['coreg_view_assets']={}
            for folder in reference_dirs.values():
                for name in ('slc','valid','latitude','longitude'):
                    asset=folder/(name+'.npy')
                    record['coreg_view_assets'][asset.relative_to(root).as_posix()]={
                        'bytes':asset.stat().st_size,'sha256':sha256_file(asset,cancelled=deadline)}
        epoch_sources={reference_date:{i:{key:str(path/(name+'.npy')) for key,name in
            [('slc','slc'),('valid','valid'),('geometric_phase','geometric_phase'),('bperp','bperp'),
             *[(name,name) for name in ('flattening_phase','atmospheric_phase',*VISIBILITY_KEYS,
                                       'visibilityReason','localIncidenceAngle')]]}
            for i,path in reference_dirs.items()}}
        for index,date in enumerate(d for d in dates if d!=reference_date):
            emit({'stage':'coregister_acquisition','date':date,'index':index,'total':len(dates)-1})
            item,_=by_date[date]
            pair_dir=root/'coregistered'/date
            child_prior=(subset_esd_prior(parent_esd_prior,
                [(reference.acquisition_id,by_date[date][1].acquisition_id)], parent_pairs=expected_pairs)
                if parent_esd_prior is not None else config.esd_prior)
            coreg_config=replace(config,unwrap=False,filter_alpha=None,esd_prior=child_prior)
            def pair_progress(event, acquisition_date=date, acquisition_index=index):
                event={**event,'acquisition_index':acquisition_index,'acquisition_total':len(dates)-1}
                if event.get('stage') in {'esd_preflight','esd_estimate'}:
                    diagnostic={**event,'date':acquisition_date,'prior':esd_priors.get(acquisition_date)}
                    section='esd_preflight' if event['stage']=='esd_preflight' else 'esd_progress'
                    record.setdefault(section,{}).setdefault(acquisition_date,[]).append(diagnostic)
                    write_json(root/'manifest.json',record)
                    event=diagnostic
                emit(event)
            if coreg_source is not None:
                import json
                result=json.loads((pair_dir/'manifest.json').read_text(encoding='utf-8'))
            else:
                try:
                    result=process_pair(ref_item['safe'],item['safe'],terrain,pair_dir,
                        reference_orbit=ref_item.get('orbit'),secondary_orbit=item.get('orbit'),
                        config=coreg_config,atmospheric_files=atmospheric_files,progress=pair_progress,
                        _prepared_swaths=(reference,by_date[date][1]),
                        cancelled=deadline,coregistration_only=ps_only,esd_roi=pixel_roi,
                        **({'crop_windows':{i:p['storage_window'] for i,p in crop_plans.items()},
                            'crop_masks':{i:reference_dirs[i]/'roi_mask.npy' for i in crop_plans}} if crop_plans else {}),
                        **({'retain_coreg_geometry':True} if retain_coreg_geometry else {}))
                except ProcessingError as exc:
                    from .esd_auto_retry import RETRYABLE
                    if not automatic_esd or exc.code not in RETRYABLE:
                        raise
                    # The pair can still fail its final ESD gate after the precheck.
                    write_json(root/'esd-coreg-rejection.json', dict(
                        schema_version='sarvex-esd-coreg-rejection/1', status='REJECTED',
                        reference_acquisition_id=reference.acquisition_id,
                        secondary_acquisition_id=by_date[date][1].acquisition_id,
                        swath=reference.swath, pixel_roi=pixel_roi,
                        code=exc.code, message=str(exc),
                        diagnostics=getattr(exc, 'esd_diagnostics', None)))
                    raise ProcessingError('ESD_PAIR_REJECTED',
                        f'{reference.acquisition_id} → {by_date[date][1].acquisition_id}: {exc}') from exc
            if {b['reference_burst'] for b in result['bursts']}!={b.index for b in bursts}:
                raise ProcessingError('COMMON_GRID_MISMATCH','Epochs do not cover identical reference bursts')
            epoch_sources[date]={}
            for b in result['bursts']:
                path=pair_dir/b['full_directory']
                epoch_sources[date][b['reference_burst']]={key:str(path/(name+'.npy')) for key,name in
                    [('slc','secondary'),('valid','valid'),('geometric_phase','geometric_phase'),('bperp','bperp'),
                     *[(name,name) for name in ('flattening_phase','atmospheric_phase',*VISIBILITY_KEYS,
                                               'visibilityReason','localIncidenceAngle')]]}
            if publish_coreg:
                receipt=pair_dir/'manifest.json'
                record['coreg_view_assets'][receipt.relative_to(root).as_posix()]={
                    'bytes':receipt.stat().st_size,'sha256':sha256_file(receipt,cancelled=deadline)}
            record['coregistered'][date]={'manifest':str((pair_dir/'manifest.json').relative_to(root)),
                                         'esd':result['esd']}
            write_json(root/'manifest.json',record)
        completed_products=0
        total_products=len(bursts)*(len(edges)+int(not ps_only)+int(export_mintpy)+int(export_ps_candidates))
        def product_progress(stage, **fields):
            emit({'stage':stage,'completed_products':completed_products,
                  'total_products':total_products,**fields})
        for rb in bursts:
            roi=roi_windows.get(str(rb.index))
            burst_record=[]
            geometry={key:str(reference_dirs[rb.index]/(key+'.npy')) for key in GEOMETRY_KEYS if key!='bperp'}
            ps_amplitude=None
            if export_ps_candidates:
                product_progress('ps_amplitude_dispersion',burst=rb.index)
                source_by_date={date:epoch_sources[date][rb.index] for date in dates}
                ps_amplitude=_write_ps_amplitude_dispersion(source_by_date,dates,
                    root/'ps_candidates'/f'burst_{rb.index:04d}',config.looks,
                    tile_rows=config.tile_rows,memory_limit_mb=config.memory_limit_mb,
                    min_valid_fraction=config.minimum_valid_fraction,cancelled=deadline)
                record['ps_candidate_sources'][str(rb.index)]={
                    key:str(Path(value).relative_to(root)) for key,value in ps_amplitude.items()}
                record.setdefault('ps_candidate_grid_contracts',{})[str(rb.index)]=str(
                    (root/'ps_candidates'/f'burst_{rb.index:04d}'/'grid.json').relative_to(root))
                completed_products+=1
            product_paths=[]
            for first,second in edges:
                product_progress('stack_interferogram',burst=rb.index,pair=[first,second])
                edge_dir=root/'bursts'/f'burst_{rb.index:04d}'/'pairs'/f'{first}_{second}'
                _form_edge(epoch_sources[first][rb.index],epoch_sources[second][rb.index],geometry,
                           edge_dir/'full',config,cancelled=deadline,roi_window=roi)
                products=build_pair_products(edge_dir/'full',edge_dir/'products',config,cancelled=deadline)
                product_paths.append(products['paths'])
                burst_record.append({'pair':[first,second], 'products':{**products,'paths':{
                    key:str(Path(value).relative_to(root)) for key,value in products['paths'].items()}}})
                completed_products+=1
            record['bursts'][str(rb.index)]=burst_record
            if not ps_only:
                product_progress('temporal_closure',burst=rb.index)
                record['temporal_closure'][str(rb.index)]=build_closure_products(
                    root/'bursts'/f'burst_{rb.index:04d}'/'closure',dates,edges,product_paths,
                    tile_rows=config.tile_rows,cancelled=deadline)
                completed_products+=1
            if export_mintpy:
                from .export import write_mintpy_inputs_streaming
                product_progress('hdf5_export',burst=rb.index)
                # Geometry has the same pixel coordinates for every edge.
                # Rebuild looked geometry using reference validity, not an
                # arbitrary first edge's possibly narrower overlap mask.
                looked_paths=_look_reference_geometry(reference_dirs[rb.index],config,
                    diagnostic_sources=product_paths,cancelled=deadline,roi_window=roi)
                geo={key:load_mmap(path) for key,path in looked_paths.items()}
                y0,y1,x0,x1=roi['processing_window'] if roi else (0,rb.lines,0,rb.samples)
                centre=rb.sensing_start+0.5*(y0+y1-1)*rb.azimuth_interval if roi else rb.sensing_mid
                position,_=reference.orbit.interpolate(centre)
                _,_,sat_height=ecef_to_llh(position)
                geocentric_radius=float(np.linalg.norm(position))-float(sat_height)
                dt=datetime.fromtimestamp(centre,timezone.utc)
                utc_seconds=dt.hour*3600+dt.minute*60+dt.second+dt.microsecond/1e6
                metadata={'RANGE_PIXEL_SIZE':rb.range_pixel_spacing*config.looks[1],
                    'AZIMUTH_TIME_INTERVAL':rb.azimuth_interval*config.looks[0],
                    'EARTH_RADIUS':geocentric_radius,'HEIGHT':float(sat_height),'CENTER_LINE_UTC':utc_seconds,
                    'STARTING_RANGE':rb.starting_range+(x0+(config.looks[1]-1)/2)*rb.range_pixel_spacing,
                    'PLATFORM':reference.platform,'ORBIT_DIRECTION':reference.direction,
                    'ALOOKS':config.looks[0],'RLOOKS':config.looks[1],
                    'REFERENCE_DATE':reference_date,'REFERENCE_BURST':rb.index,
                    'BPERP_REPRESENTATION':'difference_of_epoch_baselines_relative_to_common_reference',
                    'TERRAIN_MASK_AGGREGATION':'conservative_union_of_all_network_edges',
                    'SHADOW_MASK_CONVENTION':'true_means_excluded',
                    'LAYOVER_MASK_CONVENTION':'true_means_excluded',
                    'TERRAIN_VISIBILITY_APPLIED':str(config.terrain_visibility),
                    'SCIENTIFIC_READINESS':'NOT_VALIDATED'}
                geometry_contract={'grid':{'kind':'radar','coordinate_reference':'Sentinel-1 reference radar grid; not geocoded',
                    'reference_burst':rb.index,'reference_date':reference_date,
                    'full_resolution_shape':[y1-y0,x1-x0],'product_shape':list(geo['latitude'].shape),
                    'looks':list(config.looks),'coordinate_mapping':'per-cell measured longitude/latitude lookup after validity-weighted multilooking',
                    'lookup_pixel_identity':'zero-based row,column on the product grid',
                    'range_mapping':'RANGE_PIXEL_SIZE and STARTING_RANGE describe the looked-cell centres',
                    'azimuth_mapping':'AZIMUTH_TIME_INTERVAL and CENTER_LINE_UTC describe looked-line spacing and centre'},
                'geometry_fields':{'height':{'dataset':'height','unit':'m'},
                    'longitude':{'dataset':'longitude','unit':'degree'},
                        'latitude':{'dataset':'latitude','unit':'degree'},
                        'incidenceAngle':{'dataset':'incidenceAngle','unit':'degree'},
                        'azimuthAngle':{'dataset':'azimuthAngle','unit':'degree','convention':'ground_to_satellite_LOS_anticlockwise_from_north_degrees'}},
                    'los':{'positive':'toward_satellite','incidence_dataset':'incidenceAngle',
                        'azimuth_dataset':'azimuthAngle','vector_status':'angle lookup preserved; no ECEF vector fabricated'},
                    'units':{'displacement':'m','velocity':'m/year','longitude_latitude':'degree'},
                    'mask_semantics':{'valid':'finite observations and native status==VALID',
                        'component_datum':'input connected-component labels gate admission; output is relative to selected reference pixel and epoch'},
                    'phase_convention':record['phase_convention']}
                if roi:
                    geometry_contract['grid'].update(pixel_roi=pixel_roi,roi_window=roi)
                bundle=write_mintpy_inputs_streaming(root/'bursts'/f'burst_{rb.index:04d}'/'inputs',
                    dates,edges,product_paths,geo,rb.wavelength,metadata=metadata,
                    acquisition_instants_utc=[acquisition_instants_utc[date] for date in dates],
                    geometry_contract=geometry_contract,cancelled=deadline)
                record['exports'][str(rb.index)]={key:str(Path(value).relative_to(root)) for key,value in bundle.items()}
                close_memmaps(geo)
                completed_products+=1
            write_json(root/'manifest.json',record)
        emit({'stage':'safe_stack_verify'})
        assert_inputs_unchanged(record['inputs'])
        record['artifacts']={p.relative_to(root).as_posix():{'sha256':sha256_file(p,cancelled=deadline),'bytes':p.stat().st_size}
                             for p in sorted(root.rglob('*')) if p.is_file() and p != root/'manifest.json'
                             and p.suffix in {'.npy','.h5','.json'}}
        record['storage']=deduplicate_artifacts(root,record['artifacts'],cancelled=deadline)
        record['status']='COMPLETED'
        record['elapsed_seconds']=time.monotonic()-started
        record['manifest_path']=str(root/'manifest.json')
        finalize_qualification(record,root,policy_path=qualification_policy,evidence_path=qualification_evidence,
                               required_capabilities=capabilities,cancelled=deadline)
        write_json(root/'manifest.json',record)
        return record
    except BaseException as exc:
        record['status']='CANCELLED' if isinstance(exc,KeyboardInterrupt) or getattr(exc,'code',None)=='CANCELLED' else 'FAILED'
        record['error']={'code':getattr(exc,'code',type(exc).__name__),'message':str(exc)}
        record['elapsed_seconds']=time.monotonic()-started
        write_json(root/'manifest.json',record)
        raise
    finally:
        (root/'run.lock').unlink(missing_ok=True)
