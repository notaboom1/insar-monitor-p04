"""Embedded end-to-end Sentinel-1 IW burst-pair processor.

The host supplies local SAFE, orbit and ellipsoidal DEM files. This module
never downloads data or launches external engines. Exact-run qualification
requires independent reference evidence. Scene APIs combine these burst grids.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import math
import shutil
import time

import numpy as np

from . import __version__
from ._native import select_backend
from .coregistration import match_bursts, map_to_secondary, mapping_geometry, refine_esd, sample_burst
from .errors import ProcessingError
from .filtering import coherence, goldstein_filter, multilook
from .geometry import RegularDEM, incidence_angle
from .models import UPSTREAM_COMMIT
from .orbit import Orbit
from .phase import interferogram
from .runtime import (Deadline, assert_inputs_unchanged, check_cancelled,
                      environment_record, input_fingerprints, reserve_output,
                      sha256_file, write_json, track_memmap, managed_memmaps,
                      close_memmaps, source_digest_session)
from .archive_safe_reader import ArchiveMember, record_archive_inputs, archive_verification_session
from .safe import read_burst, read_safe
from .unwrap import unwrap_phase
from .acceptance import processing_engine_fingerprint, prepare_qualification, finalize_qualification
from .storage import deduplicate_artifacts
from .esd_prior import normalize_esd_prior, prior_for_pair, validate_esd_prior_scope


@dataclass(frozen=True)
class PairConfig:
    swath: str = 'IW2'
    polarization: str = 'VV'
    coregistration: str = 'esd'
    selected_bursts: tuple[int, ...] | None = None
    backend: str = 'auto'
    tile_rows: int = 16
    memory_limit_mb: int = 1024
    half_width: int = 4
    resampling_kernel: str = 'lanczos'
    coherence_estimator: str = 'amplitude_weighted'
    looks: tuple[int, int] = (3, 7)
    coherence_window: tuple[int, int] = (5, 5)
    minimum_valid_fraction: float = .5
    minimum_output_fraction: float = .01
    filter_alpha: float | None = None
    filter_block_size: int = 32
    unwrap: bool = False
    unwrap_method: str = 'icu_tiled'
    unwrap_minimum_coherence: float = .3
    max_unwrap_pixels: int = 4_000_000
    unwrap_tile_shape: tuple[int, int] = (1024, 1024)
    unwrap_overlap: int = 64
    unwrap_minimum_overlap_samples: int = 16
    esd_maximum_shift: float = .1
    esd_prior: dict | None = None
    esd_prior_mode: str = 'explicit'
    esd_minimum_coherence: float = .3
    esd_minimum_samples: int = 32
    esd_range_step: int = 16
    esd_azimuth_step: int = 4
    esd_maximum_samples: int = 1_000_000
    esd_residual_tolerance_pixels: float = .01
    esd_maximum_iterations: int = 3
    terrain_visibility: bool = True
    terrain_ceiling_m: float | None = None
    terrain_ray_step_m: float | None = None
    terrain_max_samples_per_ray: int = 4096
    timeout_seconds: float | None = None
    retain_ecef: bool = True

    def validate(self):
        if type(self.retain_ecef) is not bool:
            raise ProcessingError('CONFIG_INVALID', 'retain_ecef must be boolean')
        if self.swath not in {'IW1','IW2','IW3'} or self.polarization not in {'VV','VH','HH','HV'}:
            raise ProcessingError('SELECTION_INVALID', 'Select a Sentinel-1 IW swath and polarization')
        if self.esd_prior_mode not in {'explicit','auto'}:
            raise ProcessingError('CONFIG_INVALID', 'ESD prior mode must be explicit or auto')
        if self.coregistration not in {'geometry','esd'}:
            raise ProcessingError('COREGISTRATION_INVALID', 'Choose geometry or esd')
        select_backend(self.backend)
        for name in ('tile_rows','memory_limit_mb','half_width','filter_block_size','max_unwrap_pixels',
                     'esd_minimum_samples','esd_range_step','esd_azimuth_step','esd_maximum_samples','esd_maximum_iterations',
                     'terrain_max_samples_per_ray'):
            value = getattr(self,name)
            if isinstance(value,bool) or not isinstance(value,int) or value < 1:
                raise ProcessingError('CONFIG_INVALID', f'{name} must be a positive integer')
        if not 2 <= self.half_width <= 32 or self.memory_limit_mb < 64:
            raise ProcessingError('CONFIG_INVALID', 'Sinc width must be 2..32 and memory budget at least 64 MiB')
        if self.resampling_kernel not in {'lanczos','isce2_table'}:
            raise ProcessingError('CONFIG_INVALID','Unknown resampling kernel')
        if self.resampling_kernel=='isce2_table' and self.half_width!=4:
            raise ProcessingError('CONFIG_INVALID','The original ISCE2 table has exactly eight taps')
        if self.coherence_estimator not in {'amplitude_weighted','isce2_phase_only'}:
            raise ProcessingError('CONFIG_INVALID','Unknown coherence estimator')
        for name in ('looks','coherence_window','unwrap_tile_shape'):
            values = getattr(self,name)
            if len(values)!=2 or any(isinstance(v,bool) or not isinstance(v,int) or v<1 for v in values):
                raise ProcessingError('CONFIG_INVALID', name+' must contain two positive integers')
        if any(v%2==0 for v in self.coherence_window):
            raise ProcessingError('CONFIG_INVALID', 'Coherence windows must be odd')
        if self.coherence_estimator=='isce2_phase_only' and self.coherence_window[0]!=self.coherence_window[1]:
            raise ProcessingError('CONFIG_INVALID','The original ISCE2 phase-only estimator uses a square window')
        if self.coherence_estimator=='isce2_phase_only' and self.coherence_window[0]>127:
            raise ProcessingError('CONFIG_INVALID','The bounded ISCE2 phase-only window must not exceed 127')
        if math.prod(self.coherence_window)<4:
            raise ProcessingError('CONFIG_INVALID', 'Coherence window needs at least four samples')
        for name in ('minimum_valid_fraction','minimum_output_fraction'):
            if not 0 < getattr(self,name) <= 1:
                raise ProcessingError('CONFIG_INVALID', name+' must be in (0,1]')
        for name in ('unwrap_minimum_coherence','esd_minimum_coherence'):
            if not 0 <= getattr(self,name) <= 1:
                raise ProcessingError('CONFIG_INVALID', name+' must be in [0,1]')
        if self.filter_alpha is not None and (not np.isfinite(self.filter_alpha) or not 0 <= self.filter_alpha <= 1):
            raise ProcessingError('CONFIG_INVALID', 'Filter alpha must be in [0,1]')
        if self.filter_block_size<8 or self.filter_block_size%2:
            raise ProcessingError('CONFIG_INVALID', 'Filter block size must be even and >=8')
        if not np.isfinite(self.esd_maximum_shift) or self.esd_maximum_shift<=0:
            raise ProcessingError('CONFIG_INVALID', 'ESD outer shift limit must be positive')
        if self.esd_prior is not None:
            prior = normalize_esd_prior(self.esd_prior)
            if any(self.esd_residual_tolerance_pixels >= item['half_width_pixels'] for item in prior['pairs']):
                raise ProcessingError('CONFIG_INVALID', 'ESD residual tolerance must be smaller than every declared prior half-width')
        if not np.isfinite(self.esd_residual_tolerance_pixels) or not 0<self.esd_residual_tolerance_pixels<self.esd_maximum_shift:
            raise ProcessingError('CONFIG_INVALID','ESD residual tolerance must be positive and smaller than the correction prior')
        if self.timeout_seconds is not None and (not np.isfinite(self.timeout_seconds) or self.timeout_seconds<=0):
            raise ProcessingError('CONFIG_INVALID', 'Deadline must be positive seconds')
        if not isinstance(self.unwrap,bool):
            raise ProcessingError('CONFIG_INVALID', 'unwrap must be a boolean')
        if self.unwrap_method not in {'icu','icu_tiled','quality_guided'}:
            raise ProcessingError('CONFIG_INVALID','unwrap_method must be icu, icu_tiled or quality_guided')
        for name in ('unwrap_overlap','unwrap_minimum_overlap_samples'):
            if type(getattr(self,name)) is not int or getattr(self,name)<1:
                raise ProcessingError('CONFIG_INVALID',name+' must be a positive integer')
        if self.unwrap and self.unwrap_method=='icu_tiled':
            if any(size<=2*self.unwrap_overlap for size in self.unwrap_tile_shape):
                raise ProcessingError('CONFIG_INVALID','Unwrap tile dimensions must exceed twice the overlap')
            if math.prod(self.unwrap_tile_shape)>self.max_unwrap_pixels:
                raise ProcessingError('CONFIG_INVALID','Unwrap tile exceeds the per-call native pixel limit')
        if not isinstance(self.terrain_visibility,bool):
            raise ProcessingError('CONFIG_INVALID','terrain_visibility must be Boolean')
        if self.terrain_ceiling_m is not None and not np.isfinite(self.terrain_ceiling_m):
            raise ProcessingError('CONFIG_INVALID','Terrain ceiling must be a finite metre value')
        if self.terrain_ray_step_m is not None and (not np.isfinite(self.terrain_ray_step_m) or self.terrain_ray_step_m<=0):
            raise ProcessingError('CONFIG_INVALID','Terrain ray step must be positive metres')


GEOMETRY_KEYS = ('latitude','longitude','height','incidenceAngle','azimuthAngle','bperp')
VISIBILITY_KEYS = ('shadowMask','layoverMask','visibilityUnknown')


def _product_disk_bytes(config):
    unwrap=(13 if config.unwrap_method=='icu_tiled' else 9 if config.unwrap_method=='icu' else 8) if config.unwrap else 0
    return 49+17+(9 if config.filter_alpha is not None else 0)+unwrap


def _unwrap_work_disk_bytes(config,shape):
    """Conservative concurrent angle/native tile staging, beyond final products."""
    if not config.unwrap or config.unwrap_method!='icu_tiled' or min(shape)<1:
        return 0
    sums=[];tile_count=1
    for length,size in zip(shape,config.unwrap_tile_shape):
        core=size-2*config.unwrap_overlap
        count=(length+core-1)//core
        tile_count*=count
        # Expanded native tiles plus boundary halos. The expression also
        # safely overestimates the small border tiles.
        sums.append(min(length,size)*count)
    pixels=math.prod(shape)
    return 8*pixels+13*pixels+9*math.prod(sums)+4096*tile_count+16*1024**2


def _visibility(orbit,times,xyz,terrain,config,cancelled):
    from .visibility import classify_visibility
    return classify_visibility(orbit,times,xyz,terrain,
        terrain_ceiling_m=config.terrain_ceiling_m,ray_step_m=config.terrain_ray_step_m,
        max_samples_per_ray=config.terrain_max_samples_per_ray,cancelled=cancelled)


def _atmospheric_inputs(files,dates,cancelled):
    if files is None:
        return None,[]
    from .atmosphere import AtmosphericDelayGrid
    if not isinstance(files,dict) or not set(dates).issubset(files):
        raise ProcessingError('ATMOSPHERE_INPUTS','Supply an atmospheric file for every acquisition date')
    grids={};paths=[]
    for date in dict.fromkeys(dates):
        if not isinstance(files[date],(str,Path)):
            raise ProcessingError('ATMOSPHERE_INPUTS','Atmospheric inputs must be local NPZ/JSON file paths')
        path=Path(files[date]);grid=AtmosphericDelayGrid.load(path,cancelled=cancelled)
        if grid.epoch_id!=date:
            raise ProcessingError('ATMOSPHERE_EPOCH','Atmospheric file epoch does not match acquisition date')
        grids[date]=grid;paths.append(path)
        # JSON can refer to independent NPY arrays, all of which must be bound
        # to the execution fingerprint rather than just hashing the descriptor.
        if path.suffix.lower()=='.json':
            import json
            body=json.loads(path.read_text(encoding='utf-8'))
            for key in ('latitudes','longitudes','delays'):
                value=body.get(key)
                if isinstance(value,str):paths.append(path.parent/value)
    return grids,paths


def _mmap(path, shape, dtype, fill=None):
    path = Path(path)
    if path.exists():
        raise ProcessingError('ARTIFACT_EXISTS', 'Refusing to overwrite '+path.name)
    # Every row is written by the tiled processor. Eagerly filling a 3 GB burst
    # would fault every file page into memory before processing starts.
    return track_memmap(np.lib.format.open_memmap(path, mode='w+', dtype=dtype, shape=shape))


def load_mmap(path,mode='r'):
    return track_memmap(np.load(path,mmap_mode=mode,allow_pickle=False))


def _flush(arrays):
    for value in arrays.values():
        if isinstance(value,np.memmap):
            value.flush()


def prepare_swath(path, orbit_file, config, *, progress=None):
    swath = read_safe(path, swath=config.swath, polarization=config.polarization, orbit_file=orbit_file,
                      progress=progress)
    orbit = Orbit(swath.orbit.times, swath.orbit.positions, swath.orbit.velocities, backend=config.backend)
    return replace(swath,orbit=orbit)


def check_prepared_swath(swath, path, config):
    if (swath.safe_path.resolve() != Path(path).resolve() or swath.swath != config.swath
            or swath.polarization != config.polarization or swath.orbit.backend != config.backend):
        raise ProcessingError('PREPARED_SWATH_MISMATCH', 'Prepared swath does not match processing inputs')


def _dem_identity(dem):
    digest = hashlib.sha256()
    for array in (dem.latitudes, dem.longitudes, dem.heights):
        digest.update(np.asarray(array,dtype='<f8').tobytes())
    return {'kind':'regular_ellipsoidal_dem', 'shape':list(dem.heights.shape),
            'height_reference':'ELLIPSOIDAL_H', 'array_sha256':digest.hexdigest()}


def _signal_sources(swath):
    if isinstance(swath.annotation, ArchiveMember):
        # Fingerprint the immutable container once, never the disposable cache.
        swath.annotation.archive.check()
        return [swath.safe_path]
    return [swath.safe_path/'manifest.safe',swath.annotation,
            *(burst.measurement for burst in swath.bursts)]


def _tile_rows(config, width, *, geometry=True):
    # Budget includes temporary ECEF/Jacobian arrays, input SLC tiles and masks.
    bytes_per_pixel = 1100 if geometry else 160
    safe = config.memory_limit_mb*1024**2//max(1,width*bytes_per_pixel)
    if safe < 1:
        raise ProcessingError('MEMORY_BUDGET', 'Memory budget is too small even for one range line')
    return min(config.tile_rows,int(safe))


@managed_memmaps
def build_pair_products(full_directory, product_directory, config, *, cancelled=None):
    """Make looked IFG/coherence/geometry from a shared full-resolution grid."""
    source = Path(full_directory)
    target = Path(product_directory)
    target.mkdir()
    arrays = {name:load_mmap(source/(name+'.npy'))
              for name in ('reference','secondary','interferogram','valid','geometric_phase',*GEOMETRY_KEYS)}
    optional={name:load_mmap(source/(name+'.npy')) for name in
              (*VISIBILITY_KEYS,'visibilityReason','localIncidenceAngle','atmospheric_phase','flattening_phase')
              if (source/(name+'.npy')).is_file()}
    height,width = arrays['valid'].shape
    ay,rx = config.looks
    shape = (height//ay,width//rx)
    if min(shape)<1:
        raise ProcessingError('LOOKS_TOO_LARGE', 'Look factors exceed burst shape')
    out = {name:_mmap(target/(name+'.npy'),shape,dtype,fill) for name,dtype,fill in [
        ('wrapped','<c8',0),('coherence','<f4',np.nan),('valid','|u1',0),
        ('sample_count','<u4',0), *[(name,'<f8' if name in {'latitude','longitude'} else '<f4',np.nan)
                                  for name in GEOMETRY_KEYS]]}
    for name,value in optional.items():
        if name=='flattening_phase':continue
        dtype='<u2' if name=='visibilityReason' else '|u1' if name in VISIBILITY_KEYS else '<f4'
        out[name]=_mmap(target/(name+'.npy'),shape,dtype)
    tile = max(ay, (_tile_rows(config,width,geometry=False)//ay)*ay)
    halo = config.coherence_window[0]//2
    for start in range(0,shape[0]*ay,tile):
        check_cancelled(cancelled)
        stop = min(shape[0]*ay,start+tile)
        lower,upper = max(0,start-halo),min(height,stop+halo)
        mask = np.asarray(arrays['valid'][lower:upper],bool)
        if config.coherence_estimator=='isce2_phase_only':
            from .isce2_compat import phase_only_coherence
            coh,cmask=phase_only_coherence(arrays['interferogram'][lower:upper],valid=mask,
                window=config.coherence_window[0],edge=0,min_samples=4,
                memory_limit_mb=config.memory_limit_mb,cancelled=cancelled)
        else:
            coh,cmask = coherence(arrays['reference'][lower:upper],arrays['secondary'][lower:upper],
                valid=mask,window=config.coherence_window,min_samples=4,
                flatten_phase=optional.get('flattening_phase',arrays['geometric_phase'])[lower:upper])
        local = slice(start-lower,stop-lower)
        use = np.asarray(arrays['valid'][start:stop],bool) & cmask[local]
        looked,good,count = multilook(arrays['interferogram'][start:stop],config.looks,
            valid=use,min_valid_fraction=config.minimum_valid_fraction)
        looked_coh,cgood,_ = multilook(coh[local],config.looks,valid=use,
            min_valid_fraction=config.minimum_valid_fraction)
        good &= cgood
        dst = slice(start//ay,stop//ay)
        for name,value in optional.items():
            if name=='flattening_phase':continue
            block=np.asarray(value[start:stop,:shape[1]*rx])
            cells=block.reshape((stop-start)//ay,ay,shape[1],rx)
            if name in VISIBILITY_KEYS:
                looked_mask=np.any(cells,axis=(1,3));out[name][dst]=looked_mask
                if config.terrain_visibility:good &= ~looked_mask
            elif name=='visibilityReason':
                out[name][dst]=np.bitwise_or.reduce(np.bitwise_or.reduce(cells,axis=3),axis=1)
            else:
                average,agood,_=multilook(block,config.looks,valid=use[:,:shape[1]*rx],
                    min_valid_fraction=config.minimum_valid_fraction)
                out[name][dst]=np.where(agood,average,np.nan)
        out['wrapped'][dst] = np.where(good,looked,0)
        out['coherence'][dst] = np.where(good,looked_coh,np.nan)
        out['valid'][dst] = good
        out['sample_count'][dst] = count
        for key in GEOMETRY_KEYS:
            value = arrays[key][start:stop]
            if key=='azimuthAngle':
                vector,vgood,_ = multilook(np.exp(1j*np.deg2rad(value)),config.looks,
                    valid=use,min_valid_fraction=config.minimum_valid_fraction)
                value = np.rad2deg(np.angle(vector))
            else:
                value,vgood,_ = multilook(value,config.looks,valid=use,
                    min_valid_fraction=config.minimum_valid_fraction)
            out[key][dst] = np.where(good & vgood,value,np.nan)
    _flush(out)
    fraction = float(np.count_nonzero(out['valid'])/out['valid'].size)
    if fraction < config.minimum_output_fraction:
        raise ProcessingError('INSUFFICIENT_VALID_OUTPUT', f'Valid looked support {fraction:.6f} is below the configured minimum')
    phase_source = out['wrapped']
    if config.filter_alpha is not None:
        if np.prod(shape)*100 > config.memory_limit_mb*1024**2:
            raise ProcessingError('FILTER_RESOURCE_LIMIT', 'Looked filtering exceeds the memory budget; increase looks or memory_limit_mb')
        check_cancelled(cancelled)
        filtered,good = goldstein_filter(phase_source,valid=out['valid'],alpha=config.filter_alpha,
                                        block_size=config.filter_block_size)
        np.save(target/'filtered.npy',filtered,allow_pickle=False)
        np.save(target/'filtered_valid.npy',good,allow_pickle=False)
        phase_source = filtered
    else:
        good = out['valid']
    unwrap_record = None
    if config.unwrap:
        check_cancelled(cancelled)
        if config.unwrap_method!='icu_tiled' and np.prod(shape)*200 > config.memory_limit_mb*1024**2:
            raise ProcessingError('UNWRAP_RESOURCE_LIMIT', 'Unwrapping exceeds the explicit memory budget')
        angle_path=target/'icu_phase_work.npy'
        work=target/'icu_work'
        result=None;angles=None
        try:
            if config.unwrap_method=='icu_tiled':
                angles=_mmap(angle_path,shape,'<f8',np.nan)
                for row in range(0,shape[0],config.tile_rows):
                    check_cancelled(cancelled)
                    angles[row:row+config.tile_rows]=np.angle(phase_source[row:row+config.tile_rows])
            else:angles=np.angle(phase_source)
            result = unwrap_phase(angles,out['coherence'],valid=good,
                method=config.unwrap_method,minimum_quality=config.unwrap_minimum_coherence,
                max_pixels=config.max_unwrap_pixels,memory_limit_mb=config.memory_limit_mb,cancelled=cancelled,
                output_directory=work,tile_shape=config.unwrap_tile_shape,overlap=config.unwrap_overlap,
                minimum_overlap_samples=config.unwrap_minimum_overlap_samples)
            arrays={'unwrapped':result.phase,'connect_component':result.components}
            if getattr(result,'branch_cuts',None) is not None:arrays['branch_cuts']=result.branch_cuts
            for name,array in arrays.items():
                saved=_mmap(target/(name+'.npy'),shape,array.dtype)
                for row in range(0,shape[0],config.tile_rows):
                    check_cancelled(cancelled)
                    saved[row:row+config.tile_rows]=array[row:row+config.tile_rows]
                close_memmaps([saved])
            unwrap_record = {'method':result.method,'residue_count':result.residue_count,
                             'inconsistent_edges':result.inconsistent_edges,
                             'component_count':result.component_count,
                             'diagnostics':getattr(result,'diagnostics',{}),
                             'component_gauges':'Each connected component retains an unknown integer-cycle gauge'}
        finally:
            if result is not None and hasattr(result,'close'):result.close()
            if angles is not None:close_memmaps([angles])
            angle_path.unlink(missing_ok=True)
            from .runtime import _windows_long_path
            if _windows_long_path(work).exists():shutil.rmtree(_windows_long_path(work))
    paths = {p.stem:str(p) for p in sorted(target.glob('*.npy'))}
    return {'shape':list(shape), 'looks':list(config.looks), 'valid_fraction':fraction,
            'resampling_kernel':config.resampling_kernel,
            'coherence_estimator':config.coherence_estimator,
            'coherence_window':list(config.coherence_window),
            'coherence_aggregation':'mean over valid looks',
            'unwrap':unwrap_record, 'paths':paths}


def processing_capabilities(config, atmospheric_files, *, cycle_count=0):
    capabilities=['geometry','coregistration','interferogram','coherence']
    if config.unwrap:capabilities.append('unwrapping')
    if config.terrain_visibility:capabilities.append('terrain_visibility')
    if atmospheric_files is not None:capabilities.append('atmosphere')
    if cycle_count:capabilities.append('temporal_closure')
    return capabilities


@source_digest_session()
@archive_verification_session()
@managed_memmaps
def process_pair(reference_safe, secondary_safe, dem, output_directory, *,
                 reference_orbit=None, secondary_orbit=None, config=None,
                 atmospheric_files=None, qualification_policy=None, qualification_evidence=None,
                 progress=None, cancelled=None, coregistration_only=False, retain_coreg_geometry=False,
                 crop_windows=None, crop_masks=None, _prepared_swaths=None, esd_roi=None):
    """Run a local pair inside the calling Python process and return a manifest.

    All outputs use separate explicit masks. Status COMPLETED means execution
    and structural checks completed, not physical/scientific validation.
    A callback receives small dictionaries; callback exceptions abort the run.
    """
    config = PairConfig() if config is None else config
    if not isinstance(config,PairConfig):
        raise ProcessingError('CONFIG_TYPE','config must be PairConfig')
    config.validate()
    if type(coregistration_only) is not bool:
        raise ProcessingError('CONFIG_INVALID','coregistration_only must be boolean')
    if coregistration_only and atmospheric_files is not None:
        raise ProcessingError('COREG_ONLY_ATMOSPHERE_UNSUPPORTED',
            'Common-reference PS preparation does not apply atmospheric corrections')
    capabilities=processing_capabilities(config,atmospheric_files)
    if qualification_evidence is not None and qualification_policy is None:
        raise ProcessingError('QUALIFICATION_POLICY_MISSING','Evidence requires an independently supplied pre-run policy')
    qualification=(prepare_qualification(qualification_policy,capabilities) if qualification_policy is not None else None)
    engine_identity=processing_engine_fingerprint()
    check_cancelled(cancelled)
    deadline = Deadline(cancelled,config.timeout_seconds)
    dem_path = Path(dem) if isinstance(dem,(str,Path)) else None
    terrain = RegularDEM.load(dem_path) if dem_path is not None else dem
    if not isinstance(terrain,RegularDEM):
        raise ProcessingError('DEM_TYPE','Provide an explicit RegularDEM or a DEM file with ellipsoidal datum')
    if _prepared_swaths is None:
        reference = prepare_swath(reference_safe,reference_orbit,config)
        secondary = prepare_swath(secondary_safe,secondary_orbit,config)
    else:
        # Internal stack handoff. Geometry settings and source paths must agree.
        reference, secondary = _prepared_swaths
        for swath, path in ((reference, reference_safe), (secondary, secondary_safe)):
            check_prepared_swath(swath, path, config)
    dates=(reference.acquisition_id[:8],secondary.acquisition_id[:8])
    esd_prior = None
    if config.coregistration == 'esd':
        if config.esd_prior is None:
            raise ProcessingError('ESD_PRIOR_MISSING', 'ESD requires a declared acquisition-bound coarse prior')
        validate_esd_prior_scope(config.esd_prior,
                                 [(reference.acquisition_id, secondary.acquisition_id)])
        esd_prior = prior_for_pair(config.esd_prior, reference.acquisition_id, secondary.acquisition_id,
                                   config.esd_maximum_shift)
    atmosphere,atmosphere_paths=_atmospheric_inputs(atmospheric_files,dates,deadline)
    matches = match_bursts(reference,secondary,terrain,selected=config.selected_bursts,cancelled=deadline)
    if crop_windows is not None:
        if (not isinstance(crop_windows,dict) or not isinstance(crop_masks,dict)
                or set(crop_windows)!={rb.index for rb,_ in matches} or set(crop_masks)!=set(crop_windows)):
            raise ProcessingError('ROI_GRID_MISMATCH','One crop and mask is required for each selected burst')
        for rb,_ in matches:
            y0,y1,x0,x1=crop_windows[rb.index]
            if not (0<=y0<y1<=rb.lines and 0<=x0<x1<=rb.samples):
                raise ProcessingError('ROI_OUTSIDE_GRID','Crop exceeds the reference burst')
    def crop_shape(rb):
        if crop_windows is None: return rb.lines,rb.samples
        y0,y1,x0,x1=crop_windows[rb.index]
        return y1-y0,x1-x0
    inputs = [Path(reference_safe),Path(secondary_safe),
              *([dem_path] if dem_path else []),
              *[Path(p) for p in (reference_orbit,secondary_orbit) if p is not None],*atmosphere_paths]
    if qualification_policy is not None:
        inputs.append(Path(qualification_policy))
    if esd_prior and esd_prior['source'].get('evidence_path'):
        inputs.append(Path(esd_prior['source']['evidence_path']))
    environment = environment_record()
    dem_identity = _dem_identity(terrain)
    root = reserve_output(output_directory,inputs)
    started = time.monotonic()
    record = {'schema_version':'2.0','kind':'ISCE2_S1_COREGISTRATION' if coregistration_only else 'ISCE2_S1_PAIR',
        'status':'IN_PROGRESS','engine':{'name':'isce2-s1','version':__version__,'upstream_commit':UPSTREAM_COMMIT},
        'reference':reference.acquisition_id,'secondary':secondary.acquisition_id,
        'reference_date':reference.acquisition_id[:8],'secondary_date':secondary.acquisition_id[:8],
        'swath':config.swath,'polarization':config.polarization,'relative_orbit':reference.relative_orbit,
        'direction':reference.direction,'platform':reference.platform,
        'phase_convention':'reference_times_conjugate_secondary; flat_phase_subtracted_once',
        'phase_units':'radian','range_units':'metre','los_range_change':'away_positive',
        'geometry_grid':'reference_radar_per_burst','height_reference':'ELLIPSOIDAL_H',
        'scientific_readiness':'NOT_VALIDATED','scientific_acceptance':False,
        'engine_fingerprint':engine_identity,'qualification_request':qualification,
        'required_capabilities':capabilities,
        'started_utc':datetime.now(timezone.utc).isoformat(), 'config':asdict(config),
        'environment':environment, 'dem':dem_identity,
        'orbit_sources':{'reference':reference.orbit_source,'secondary':secondary.orbit_source},
        'terrain_visibility':{'applied':config.terrain_visibility,'unknown_is_excluded':config.terrain_visibility,
                              'terrain_ceiling_m':config.terrain_ceiling_m},
        'atmosphere':{'applied':atmosphere is not None},
        'limitations':['Use process_scene_pair for a combined burst/swath geographic product',
                       'Scientific qualification requires scope-bound evidence'], 'bursts':[]}
    def emit(event):
        check_cancelled(deadline)
        if event.get('stage') == 'esd_preflight':
            diagnostic = {**event, 'prior': esd_prior}
            record.setdefault('esd_preflight', []).append(diagnostic)
            write_json(root/'manifest.json',record)
            event = diagnostic
        if progress:
            progress(event)
    try:
        write_json(root/'manifest.json',record)
        emit({'stage':'input_fingerprints'})
        files = _signal_sources(reference)+_signal_sources(secondary)+[p for p in (dem_path,reference_orbit,secondary_orbit) if p is not None]+atmosphere_paths
        if qualification_policy is not None:
            files.append(Path(qualification_policy))
        if esd_prior and esd_prior['source'].get('evidence_path'):
            files.append(Path(esd_prior['source']['evidence_path']))
        record_archive_inputs(record, (reference, secondary), deadline)
        record['inputs'] = input_fingerprints(files,cancelled=deadline,register_sources=True)
        if coregistration_only:
            # Persist only the common-grid SLC, validity, measured phase and
            # geometry consumed by the PS stack adapter. Skip IFGs, coherence,
            # multilooked pair products and unwrapping work arrays.
            needed = sum(crop_shape(rb)[0]*crop_shape(rb)[1]*(80 if retain_coreg_geometry else 49) for rb, _ in matches)
        else:
            product_bytes=_product_disk_bytes(config)
            needed = sum(crop_shape(rb)[0]*crop_shape(rb)[1]*(118 if config.retain_ecef else 94)
                         +(crop_shape(rb)[0]//config.looks[0])*(crop_shape(rb)[1]//config.looks[1])*product_bytes
                         for rb,_ in matches)
            needed += max((_unwrap_work_disk_bytes(config,(rb.lines//config.looks[0],rb.samples//config.looks[1]))
                           for rb,_ in matches),default=0)
        if shutil.disk_usage(root).free < needed+64*1024**2:
            raise ProcessingError('DISK_BUDGET', 'Insufficient disk for explicit full-resolution products')
        shift = esd_prior['center_pixels'] if esd_prior else 0.
        if config.coregistration=='esd':
            emit({'stage':'esd'})
            history=[]
            for iteration in range(config.esd_maximum_iterations+1):
                estimate = refine_esd(reference,secondary,matches,terrain,
                    maximum_shift=esd_prior['half_width_pixels'],minimum_coherence=config.esd_minimum_coherence,
                    min_samples=config.esd_minimum_samples,half_width=config.half_width,backend=config.backend,
                    resampling_kernel=config.resampling_kernel,memory_limit_mb=config.memory_limit_mb,
                    range_step=config.esd_range_step,azimuth_step=config.esd_azimuth_step,
                    max_samples=config.esd_maximum_samples,cancelled=deadline,progress=emit,applied_shift=shift,
                    pixel_roi=esd_roi)
                estimate_record={'iteration':iteration,'applied_shift_pixels':shift,**asdict(estimate)}
                history.append(estimate_record)
                record['esd_progress']={'prior':esd_prior,'history':[dict(value) for value in history],
                                        'accumulated_shift_pixels':shift}
                write_json(root/'manifest.json',record)
                emit({'stage':'esd_estimate',**estimate_record,
                      'accumulated_shift_pixels':shift,'prior':esd_prior})
                if iteration>0 and abs(estimate.offset_pixels)<=config.esd_residual_tolerance_pixels:
                    break
                if iteration==config.esd_maximum_iterations:
                    raise ProcessingError('ESD_RESIDUAL','Corrected overlap residual exceeds the configured pixel tolerance')
                shift += estimate.offset_pixels
                lower = esd_prior['center_pixels'] - esd_prior['half_width_pixels']
                upper = esd_prior['center_pixels'] + esd_prior['half_width_pixels']
                record['esd_progress']['accumulated_shift_pixels']=shift
                record['esd_progress']['within_prior_interval']=lower <= shift <= upper
                write_json(root/'manifest.json',record)
                if shift < lower or shift > upper:
                    raise ProcessingError('ESD_PRIOR_EXCEEDED','Accumulated correction exceeds the declared acquisition-bound prior interval')
            record['esd']={'applied':True,'history':history,'residual_offset_pixels':estimate.offset_pixels,
                'residual_tolerance_pixels':config.esd_residual_tolerance_pixels,
                'prior':esd_prior,'accumulated_shift_pixels':shift,
                'prior_interval_pixels':[esd_prior['center_pixels']-esd_prior['half_width_pixels'],
                                         esd_prior['center_pixels']+esd_prior['half_width_pixels']],
                'method':'overlap_circular_fit_with_numerical_resampling_sensitivity',
                'coherence_estimator':'amplitude_weighted_3x3',
                'interpretation':'Engineering residual check; not independent geodetic validation'}
            record.pop('esd_progress',None)
        else:
            record['esd']={'applied':False,'reason':'Explicit geometry-only configuration'}
        record['applied_secondary_azimuth_shift_pixels'] = shift
        for pair_index,(rb,sb) in enumerate(matches):
            emit({'stage':'burst','burst':rb.index,'completed':pair_index,'total':len(matches)})
            directory = root/f'burst_{rb.index:04d}'
            full = directory/'full'
            full.mkdir(parents=True)
            y0,y1,x0,x1=crop_windows[rb.index] if crop_windows else (0,rb.lines,0,rb.samples)
            shape=(y1-y0,x1-x0)
            roi_mask=None
            if crop_windows:
                roi_mask=track_memmap(np.load(crop_masks[rb.index],mmap_mode='r',allow_pickle=False))
                if roi_mask.shape!=shape or roi_mask.dtype.kind not in 'bu':
                    raise ProcessingError('ROI_GRID_MISMATCH','Invalid cropped AOI mask')
            fields = ([('secondary','<c8',0),('valid','|u1',0),('geometric_phase','<f8',np.nan)] +
                [(name,'<f8' if name in {'latitude','longitude'} else '<f4',np.nan) for name in GEOMETRY_KEYS])
            if not coregistration_only:
                fields += [('reference','<c8',0),('interferogram','<c8',0)]
            if not coregistration_only or retain_coreg_geometry:
                fields += [('flattening_phase','<f8',np.nan),('atmospheric_phase','<f8',np.nan),
                    ('shadowMask','|u1',0),('layoverMask','|u1',0),('visibilityUnknown','|u1',0),
                    ('visibilityReason','<u2',0),('localIncidenceAngle','<f4',np.nan)]
            out = {name:_mmap(full/(name+'.npy'),shape,dtype,fill) for name,dtype,fill in fields}
            if not coregistration_only and config.retain_ecef:
                out['ecef']=_mmap(full/'ecef.npy',(*shape,3),'<f8',np.nan)
            tile = _tile_rows(config,rb.samples)
            source_pixels = max(1,config.memory_limit_mb*1024**2//64)
            for start in range(y0,y1,tile):
                check_cancelled(deadline)
                stop=min(y1,start+tile)
                dest=slice(start-y0,stop-y0)
                rows=np.arange(start,stop,dtype=float)[:,None]
                cols=np.arange(x0,x1,dtype=float)[None,:]
                mapping=map_to_secondary(reference,secondary,rb,sb,terrain,rows,cols,
                                          azimuth_shift=shift,cancelled=deadline)
                ref,rmask=read_burst(rb,start,stop,col_start=x0,col_stop=x1)
                sec,smask=sample_burst(secondary,sb,mapping.secondary_rows,mapping.secondary_columns,
                    half_width=config.half_width,backend=config.backend,max_source_pixels=source_pixels,
                    resampling_kernel=config.resampling_kernel,memory_limit_mb=config.memory_limit_mb,
                    cancelled=deadline)
                good=mapping.valid & rmask & smask
                if roi_mask is not None: good &= roi_mask[dest]!=0
                geo=mapping_geometry(reference,secondary,mapping,cancelled=deadline)
                if config.terrain_visibility:
                    vis_ref=_visibility(reference.orbit,mapping.reference_times,mapping.xyz,terrain,config,deadline)
                    vis_sec=_visibility(secondary.orbit,mapping.secondary_times,mapping.xyz,terrain,config,deadline)
                    if not coregistration_only or retain_coreg_geometry:
                        out['shadowMask'][dest]=vis_ref.shadow|vis_sec.shadow
                        out['layoverMask'][dest]=vis_ref.layover|vis_sec.layover
                        out['visibilityUnknown'][dest]=vis_ref.unknown|vis_sec.unknown
                        out['visibilityReason'][dest]=vis_ref.reason_codes|vis_sec.reason_codes
                        out['localIncidenceAngle'][dest]=vis_ref.local_incidence_angle
                    good &= vis_ref.usable & vis_sec.usable
                elif not coregistration_only or retain_coreg_geometry:
                    out['shadowMask'][dest]=0;out['layoverMask'][dest]=0
                    out['visibilityUnknown'][dest]=1;out['visibilityReason'][dest]=0
                    out['localIncidenceAngle'][dest]=np.nan
                atmospheric_phase=np.zeros(good.shape,float)
                if atmosphere is not None:
                    from .atmosphere import pair_atmospheric_phase
                    sec_inc=incidence_angle(secondary.orbit,mapping.secondary_times,mapping.xyz,
                                            cancelled=deadline)
                    correction=pair_atmospheric_phase(atmosphere[dates[0]],atmosphere[dates[1]],
                        geo['latitude'],geo['longitude'],reference_times=mapping.reference_times,
                        secondary_times=mapping.secondary_times,reference_incidence=geo['incidenceAngle'],
                        secondary_incidence=sec_inc,wavelength_reference=rb.wavelength,
                        wavelength_secondary=sb.wavelength,reference_epoch=dates[0],secondary_epoch=dates[1],cancelled=deadline)
                    good &= correction.valid;atmospheric_phase=correction.phase
                    if 'model' not in record['atmosphere']:
                        record['atmosphere']['model']={key:value for key,value in correction.metadata.items() if key!='coverage'}
                        record['atmosphere']['model']['coverage']={'valid':0,'total':0,
                            'scope':'sum_of_sampled_reference_radar_pixels_across_all_tiles_and_bursts'}
                    coverage=record['atmosphere']['model']['coverage']
                    coverage['valid']+=int(correction.metadata['coverage']['valid'])
                    coverage['total']+=int(correction.metadata['coverage']['total'])
                flatten=mapping.flatten_phase+atmospheric_phase
                if coregistration_only:
                    good &= np.isfinite(ref) & np.isfinite(sec)
                else:
                    ifg,good=interferogram(ref,sec,valid=good,flatten_phase=flatten)
                    out['reference'][dest]=np.where(good,ref,0)
                    out['interferogram'][dest]=ifg
                    if config.retain_ecef:
                        out['ecef'][dest]=np.where(good[...,None],mapping.xyz,np.nan)
                if not coregistration_only or retain_coreg_geometry:
                    out['flattening_phase'][dest]=np.where(good,flatten,np.nan)
                    out['atmospheric_phase'][dest]=np.where(good,atmospheric_phase,np.nan)
                out['secondary'][dest]=np.where(good,sec,0)
                out['valid'][dest]=good
                out['geometric_phase'][dest]=np.where(good,mapping.flatten_phase,np.nan)
                for key in GEOMETRY_KEYS:
                    out[key][dest]=np.where(good,geo[key],np.nan)
                emit({'stage':'resampling','burst':rb.index,'burst_position':pair_index,'burst_total':len(matches),
                      'completed_rows':stop-y0,'total_rows':y1-y0})
            _flush(out)
            denominator=int(np.count_nonzero(roi_mask)) if roi_mask is not None else out['valid'].size
            if denominator<=0: raise ProcessingError('ROI_EMPTY','No requested AOI pixels')
            fraction=float(np.count_nonzero(out['valid'])/denominator)
            if fraction<config.minimum_output_fraction:
                raise ProcessingError('INSUFFICIENT_VALID_GEOMETRY', f'Burst {rb.index} has only {fraction:.6f} valid support')
            close_memmaps(out)
            products=None
            if not coregistration_only:
                emit({'stage':'pair_products','burst':rb.index})
                products=build_pair_products(full,directory/'products',config,cancelled=deadline)
                products['paths']={key:str(Path(path).relative_to(root)) for key,path in products['paths'].items()}
            record['bursts'].append({'reference_burst':rb.index,'secondary_burst':sb.index,
                'full_directory':str(full.relative_to(root)),'full_shape':list(shape),
                'full_valid_fraction':fraction,'wavelength':rb.wavelength,
                'sensing_start':rb.sensing_start+y0*rb.azimuth_interval,'azimuth_interval':rb.azimuth_interval,
                'starting_range':rb.starting_range+x0*rb.range_pixel_spacing,'range_pixel_spacing':rb.range_pixel_spacing,
                **({'parent_window':[y0,y1,x0,x1],'parent_shape':[rb.lines,rb.samples]} if crop_windows else {}),
                'coregistration_only':coregistration_only,'products':products})
            write_json(root/'manifest.json',record)
        assert_inputs_unchanged(record['inputs'])
        emit({'stage':'output_fingerprints'})
        record['artifacts']={p.relative_to(root).as_posix():{'sha256':sha256_file(p,cancelled=deadline),'bytes':p.stat().st_size}
                             for p in sorted(root.rglob('*.npy'))}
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
