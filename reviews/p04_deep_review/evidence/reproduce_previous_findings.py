"""Offline negative contract probes for p04. TEST-ONLY, no SAR or downloads.
Usage: python reproduce_review_findings.py /path/to/insar-monitor-p04-main
These probes reproduce behaviors, not scientific accuracy or physical data.
No source files are edited. All fake input bytes live in a temporary directory.
"""
from __future__ import annotations
import argparse, contextlib, copy, hashlib, importlib, io, json, sys, tempfile
from pathlib import Path
import numpy as np

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('repo',type=Path); p.add_argument('--output',type=Path)
    args=p.parse_args(); repo=args.repo.resolve()
    sys.path[:0]=[str(repo/'src'), str(repo/'scripts')]
    from insar_monitor.processing.preprocessing import prepare_inputs
    checks=[]
    with tempfile.TemporaryDirectory(prefix='p04-negative-contract-') as tmp:
        root=Path(tmp)
        def asset(kind, name, bid=None):
            data=('SYNTHETIC_CONTRACT_TEST_ONLY:'+name).encode()
            (root/name).write_bytes(data)
            a=dict(kind=kind,source='TEST_ONLY',identifier=name,relative_path=name,
                   size_bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
            if bid is not None:a['burst_id']=bid
            return a
        bid='087_185683_IW2'
        def acq(i,day):
            return dict(acquisition_id=f'TEST_ONLY_{i}',scene_id=f'TEST_ONLY_SCENE_{i}',
                platform='Sentinel-1A',mode='IW',swath='IW2',polarization='VV',
                start_utc=f'2021-01-{day:02d}T10:00:00Z',stop_utc=f'2021-01-{day:02d}T10:00:10Z',
                burst_layout=[bid],assets=[asset('SLC_BURST',f'slc{i}.bin',bid)])
        grid=dict(crs='EPSG:4326',width=2,height=2,geotransform=[10,.01,0,45,0,-.01],grid_id='TEST_GRID')
        request=dict(acquisitions=[acq(1,1),acq(2,13)],
            orbits=[dict(asset=asset('ORBIT','orbit.bin'),orbit_type='POEORB',platform='Sentinel-1A',
                         valid_from_utc='2020-12-31T00:00:00Z',valid_to_utc='2021-01-15T00:00:00Z',product_version='TEST')],
            dem=dict(asset=asset('DEM','dem.bin'),version='TEST',grid=grid,height_units='m',
                     height_reference='ELLIPSOIDAL_H',vertical_datum='TEST_WGS84'),
            masks=[dict(asset=asset('MASK','mask.bin'),purpose='VALID_SAMPLE',grid=grid,parameters={},
                        values=dict(valid=1,invalid=0,nodata=-1),exclusion_reasons={'invalid':'TEST'})],
            expected_height_reference='ELLIPSOIDAL_H',engine=dict(name='TEST_ONLY',version='0',build_digest='a'*64),
            source_commit='TEST_ONLY_NOT_A_COMMIT',parameters={},
            master_criteria=[dict(key='TEST_SCORE',direction='MAXIMIZE')],
            master_candidates=[dict(acquisition_id=f'TEST_ONLY_{i}',eligible=True,measured_criteria={'TEST_SCORE':float(3-i)}) for i in (1,2)])
        def probe(name, value, description):
            try:
                r=prepare_inputs(value,root)
                item=dict(name=name,accepted=True,status=r['status'],scientific_readiness=r['scientific_readiness'],detail=description)
            except Exception as e:
                item=dict(name=name,accepted=False,error_type=type(e).__name__,error=str(e),detail=description)
            checks.append(item)
        probe('no_annotation_or_manifest',copy.deepcopy(request),'Both acquisitions contain only SLC_BURST assets. Declared byte hashes verify; no annotation/SAFE manifest required.')
        value=copy.deepcopy(request)
        value['acquisitions'][1].update(swath='IW1',polarization='HH',burst_layout=['088_188001_IW1'])
        value['acquisitions'][1]['assets'][0]['burst_id']='088_188001_IW1'
        probe('mixed_swath_polarization_and_burst_layout',value,'IW2/VV and IW1/HH are accepted in one preparation request; relative orbit/direction have no schema fields.')
        value=copy.deepcopy(request)
        value['dem']['grid']['geotransform']=[0,0,0,0,0,0]
        value['masks'][0]['grid']['geotransform']=[0,0,0,0,0,0]
        probe('singular_grid',value,'Zero determinant affine accepted despite being a structurally degenerate grid.')
        value=copy.deepcopy(request)
        value['dem']['grid']['crs']='THIS_IS_NOT_A_CRS'
        value['masks'][0]['grid']['crs']='THIS_IS_NOT_A_CRS'
        probe('invalid_crs',value,'Nonempty arbitrary text accepted as a CRS.')
        # Control: confirm this is not just a blanket acceptance function.
        value=copy.deepcopy(request);value['dem']['asset']['sha256']='0'*64
        probe('checksum_mismatch_control',value,'Must reject. Demonstrates file-byte integrity checks are active.')
        # Broken success contract: fake external engine exits zero without outputs.
        control=importlib.import_module('run_same_platform_snap_control')
        runner=importlib.import_module('run_same_platform_geometric_phase')
        base=root/'runner';prior=base/'snap-v4';prior.mkdir(parents=True)
        files={name:root/(name+'.bin') for name in ('reference','secondary','dem')}
        for path in files.values():path.write_bytes(b'TEST_ONLY_SOURCE')
        (prior/'aoi-patch-diagnostics.json').write_text(json.dumps({'evidence_sha256':{str(path):hashlib.sha256(path.read_bytes()).hexdigest() for path in files.values()}}))
        control.graph(prior/'back-geocoding-aoi.xml',[
            ('Reference','Read',[],{'file':str(files['reference'])}),
            ('Secondary','Read',[],{'file':str(files['secondary'])}),
            ('BackGeocoding','Back-Geocoding',['Reference','Secondary'],{'externalDEMFile':str(files['dem'])})])
        old=(control.control,control.root,control.run,sys.argv)
        try:
            control.control=base
            control.run=lambda *a,**kw:dict(exit_code=0,elapsed_seconds=0.0)
            sys.argv=['TEST_ONLY_RUNNER']
            with contextlib.redirect_stdout(io.StringIO()):runner.main()
            result=json.loads((base/'snap-v5-geometric-phase/execution.json').read_text())
            checks.append(dict(name='zero_exit_missing_outputs',status=result['status'],
                 output_sha256=result.get('output_sha256'),error=result.get('error'),
                 scientific_readiness=result['scientific_readiness'],
                 detail='Only the external engine boundary is stubbed. No output DIMAP/raster was produced. Actual runner.main returned normally.'))
        finally:control.control,control.root,control.run,sys.argv=old
    # Pure mathematical demonstration, not drawn from the user's SAR measurements.
    n=30; pairs=[(i,j) for i in range(n) for j in range(i+1,n)]
    B=np.zeros((len(pairs),n));index={ij:i for i,ij in enumerate(pairs)}
    for row,(i,j) in enumerate(pairs):B[row,i]=-1;B[row,j]=1
    C=[]
    for i in range(n):
        for j in range(i+1,n):
            for k in range(j+1,n):
                row=np.zeros(len(pairs));row[index[i,j]]=1;row[index[j,k]]=1;row[index[i,k]]=-1;C.append(row)
    C=np.asarray(C);phi=np.linspace(0,2,n)+.2*np.sin(np.arange(n));integers=np.zeros(n,dtype=int);integers[7]=1;integers[18]=-2
    y=B@phi;alt=B@(phi+2*np.pi*integers)
    checks.append(dict(name='integer_cycle_gauge_mathematical_example',epochs=n,interferograms=len(pairs),triangles=len(C),
        max_CB=float(np.max(abs(C@B))),max_wrapped_phasor_difference=float(np.max(abs(np.exp(1j*y)-np.exp(1j*alt)))),
        max_closure_difference_rad=float(np.max(abs(C@alt-C@y))),
        detail='Synthetic algebraic example. Node-wise 2pi integer shifts cannot be seen from wrapped observations or temporal closure alone. Not an audit of missing ZEGV products.'))
    report=dict(scope='OFFLINE_SYNTHETIC_NEGATIVE_CONTRACT_PROBES_NOT_SCIENCE_VALIDATION',source_modified=False,checks=checks)
    text=json.dumps(report,ensure_ascii=False,indent=2)
    if args.output:args.output.write_text(text+'\n',encoding='utf-8')
    print(text)
if __name__=='__main__':main()
