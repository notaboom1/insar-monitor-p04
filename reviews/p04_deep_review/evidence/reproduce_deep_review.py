"""Offline defect probes against an unchanged p04 checkout.

All constructed inputs are SYNTHETIC SOFTWARE TEST DATA, not SAR observations.
Network boundaries use HTTPX MockTransport; no live requests or heavy engines.
A 'reproduced' entry means the undesirable behavior was observed, not science PASS.
Usage: python reproduce_deep_review.py /path/to/checkout [output.json]
"""
from __future__ import annotations
import ast, copy, hashlib, importlib.util, json, os, signal, subprocess, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT=Path(sys.argv[1]).resolve()
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts'),str(ROOT/'tests')]
os.environ['INSAR_LIVE_TEST']='0'
import httpx
import numpy as np
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union
from insar_monitor import provenance
from insar_monitor.phase_diagnostics import interferogram_algebra_diagnostics
from insar_monitor.deburst_diagnostics import deburst_row_candidates
from insar_monitor.config import Settings, StackPolicy
from insar_monitor.models import Scene, SearchRequest, DiscoveryResult
from insar_monitor.subset import prepare_subset
from insar_monitor.aoi import coverage_fraction
from insar_monitor.http_source import AsfHttpSource
from insar_monitor.burst_assets import BurstAssetDownloader
from insar_monitor.download_config import DownloadSettings
from insar_monitor.transfer import Credentials
from insar_monitor.providers.cdse import CdseClient,CdseCredentials,CdseBurst,CDSE_BURSTS_URL
from insar_monitor.multiburst import prepare_multiburst_request
from test_multiburst import two_burst_plan
from test_burst_assets import scene as asset_scene
from test_cdse import RECORD, BURST_ID, zip_bytes
from m02_helpers import rehash

RESULTS=[]
def probe(id, f):
    try:
        val=f()
        RESULTS.append({'id':id,**val})
    except Exception as e:
        RESULTS.append({'id':id,'probe_error':type(e).__name__,'detail':str(e)[:500]})
def load_script(name):
    spec=importlib.util.spec_from_file_location('review_'+Path(name).stem,ROOT/'scripts'/name)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

with tempfile.TemporaryDirectory(prefix='p04-review-') as td:
    T=Path(td)
    def nested_hash():
        p=T/'hash_package';(p/'processing').mkdir(parents=True)
        (p/'provenance.py').write_text('ROOT = 1\n')
        nested=p/'processing/isce2.py';nested.write_text('VALUE = 1\n')
        with patch.object(provenance,'__file__',str(p/'provenance.py')):
            a=provenance.code_hash();nested.write_text('VALUE = 2\n');b=provenance.code_hash()
        return {'reproduced':a==b,'hash_before':a,'hash_after':b,'expected':'nested code change invalidates source identity'}
    probe('R01_NESTED_CODE_HASH',nested_hash)
    def circular():
        a=np.ones((1,2),complex);z=np.exp(1j*np.deg2rad([[179,-179]]))
        v=interferogram_algebra_diagnostics(a,a,z,np.zeros((1,2)))
        actual=v['circular_phase_error_rad']['mean_signed'];desired=float(np.angle(np.mean(z)))
        return {'reproduced':abs(actual)<1e-12 and abs(abs(desired)-np.pi)<1e-12,
                'reported_mean_rad':actual,'circular_mean_rad':desired,'rms_still_exposes_large_error':v['circular_phase_error_rad']['rms']}
    probe('R02_CIRCULAR_MEAN',circular)
    def endpoint():
        v=deburst_row_candidates([0.],10,1.,[0,8,9])
        return {'reproduced':v[-1]['source_rows']==[], 'mapping':v,
                'qualification':'Current half-open time domain excludes final stored row; validate intended SNAP contract before changing interval.'}
    probe('R03_DEBURST_TERMINAL_ROW',endpoint)
    def import_retry():
        base=T/'import';base.mkdir();source=base/'source.xml';source.write_bytes(b'<html/>')
        c=BurstAssetDownloader(DownloadSettings(cache_dir=base/'cache',reserve_free_bytes=0),
            client=httpx.Client(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(RuntimeError('network forbidden')))),credentials=Credentials())
        errors=[]
        try:
            for payload in (b'<html/>',b'<burst/>'):
                source.write_bytes(payload)
                try:c.import_local_asset(asset_scene(),'xml',source);errors.append(None)
                except Exception as e:errors.append({'type':type(e).__name__,'message':str(e)})
            return {'reproduced':all(errors),'first_invalid_then_valid_errors':errors,
                    'retained_files':[str(p.relative_to(base)) for p in base.rglob('*') if p.is_file()]}
        finally:c.close()
    probe('R04_POISONED_LOCAL_IMPORT',import_retry)
    def requests_budget():
        seen=[]
        def h(r):
            seen.append(str(r.url));return httpx.Response(503) if len(seen)<3 else httpx.Response(200,json={'type':'FeatureCollection','features':[]})
        c=httpx.Client(transport=httpx.MockTransport(h))
        s=AsfHttpSource(Settings(max_requests=1,retries=2,retry_backoff_s=0),c)
        try:r=s.fetch({'start':'2020-01-01T00:00:00+00:00','end':'2020-01-02T00:00:00+00:00'},max_products=5)
        finally:c.close()
        return {'reproduced':len(seen)>1,'configured_max_requests':1,'actual_http_attempts':len(seen),'reported_request_count':r.request_count}
    probe('R05_ASF_RETRY_REQUEST_BUDGET',requests_budget)
    def invalid_cdse():
        v=copy.deepcopy(RECORD);v.update(BurstId=-3.7,RelativeOrbitNumber=999.8)
        v['ContentDate']={'Start':'2021-01-03T00:00:00','End':'2021-01-01T00:00:00'}
        x=CdseBurst.from_record(v)
        return {'reproduced':x.burst_id==-3 and x.relative_orbit_number==999 and x.content_start>x.content_end,
                'accepted':x.model_dump(),'expected':'Reject fractional/negative identities, invalid orbit and naive/reversed times'}
    probe('R06_CDSE_INVALID_METADATA',invalid_cdse)
    def cdse_json_budget():
        count=[0]
        class Chunks(httpx.SyncByteStream):
            def __iter__(self):
                for _ in range(128):count[0]+=1024;yield b'x'*1024
        c=CdseClient(client=httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,headers={'content-type':'application/json'},stream=Chunks()))),credentials=CdseCredentials(token='TEST_ONLY'),max_response_bytes=1024)
        err=None
        try:c._get_json(CDSE_BURSTS_URL)
        except Exception as e:err=type(e).__name__
        finally:c.client.close()
        return {'reproduced':count[0]>2048,'configured_bytes':1024,'consumed_before_rejection_bytes':count[0],'error':err}
    probe('R07_CDSE_EAGER_RESPONSE',cdse_json_budget)
    def cdse_deadline():
        data=zip_bytes()
        class Slow(httpx.SyncByteStream):
            def __iter__(self):time.sleep(.03);yield data
        c=CdseClient(client=httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,headers={'content-type':'application/zip','content-length':str(len(data))},stream=Slow()))),
          credentials=CdseCredentials(token='TEST_ONLY'),settings=DownloadSettings(deadline_s=.001,reserve_free_bytes=0))
        start=time.monotonic()
        try:r=c.download_burst(BURST_ID,T/'slow.zip',validate_catalogue=False)
        finally:c.client.close()
        elapsed=time.monotonic()-start
        return {'reproduced':elapsed>.001 and r['status']=='CDSE_BURST_ARCHIVE_RECEIVED','configured_deadline_s':.001,'elapsed_s':elapsed,'status':r['status']}
    probe('R08_CDSE_DEADLINE',cdse_deadline)
    def low_coverage():
        v=two_burst_plan();v['epoch_coverage_checks'][0].update(target_coverage_fraction=0.,processing_coverage_fraction=0.,problems=[]);rehash(v)
        r=prepare_multiburst_request(v,0,0,T/'not-executed')
        r=r.model_dump()
        return {'reproduced':r['status']=='MULTIBURST_REQUEST_PREPARED_NOT_EXECUTED','status':r['status'],'coverage':r['catalogue_footprint_coverage'],
                'qualification':'Self-hash is not a validation predicate. This probes downstream readiness, not forgery of a provider signature.'}
    probe('R09_ZERO_COVERAGE_ACCEPTED',low_coverage)
    def mismatch_exit():
        m=load_script('compare_parent_slc_bursts.py')
        result={'status':'PARENT_SLC_BURST_SAMPLE_MISMATCH','complex_samples_compared':10,'mismatching_complex_samples':1,
                'measurement_bytes_read':0,'measurement_transfer_bytes_upper_bound':1024}
        with patch.object(m,'run',return_value=result):code=m.main(['--output',str(T/'mismatch.json')])
        return {'reproduced':code==0,'reported_mismatches':1,'actual_exit_code':code,'expected_exit_code':'nonzero'}
    probe('R10_PARENT_MISMATCH_EXIT_ZERO',mismatch_exit)
    def real_raster_accepted():
        m=load_script('compare_parent_slc_bursts.py')
        meta=dict(shape=(2,3),dtype='float32',byteorder='<',compression=1,rows_per_strip=1,dataoffsets=(8,20),databytecounts=(12,12),bits_per_sample=32,samples_per_pixel=1)
        count=m.validate_raster_layout(meta,2,3,'SYNTHETIC_REAL_FLOAT32')
        return {'reproduced':count==12,'accepted_dtype':'float32','row_bytes':count,
                'qualification':'Layout helper accepts detected data; parent/source equal dtype alone does not prove complex I/Q.'}
    probe('R11_PARENT_REAL_RASTER_LAYOUT',real_raster_accepted)
    def duplicate_coverage():
        area=mapping(box(10,45,10.01,45.01));half=mapping(box(10,45,10.005,45.01))
        q=SearchRequest(aoi=area,start='2020-01-01',end='2020-01-31',directions=['ASCENDING'],reference_buffer_m=0,
                        stack_policy=StackPolicy(min_temporal_fraction=.1))
        slc=[];bursts=[]
        for i,day in enumerate((4,16,28)):
            dt=datetime(2020,1,day,tzinfo=timezone.utc);parent=f'S1A_IW_SLC__1SDV_202001{day:02d}T000000_202001{day:02d}T000030_03286{i}_ABCDEF_F00D'
            s=Scene(granule_id=parent+'-SLC',platform='Sentinel-1A',direction='ASCENDING',relative_orbit=64,absolute_orbit=32860+i,
                    polarization='VV',available_polarizations=['VV'],acquired_at=dt,product_type='SLC',footprint=area,url='https://datapool.asf.alaska.edu/test-only.zip')
            slc.append(s)
            for suffix,foot,proc in [('OLD',area,datetime(2020,2,1,tzinfo=timezone.utc)),('NEW',half,datetime(2020,2,2,tzinfo=timezone.utc))]:
                b=s.model_copy(update={'granule_id':f'S1_136231_IW2_202001{day:02d}T000000_VV_{suffix}-BURST','product_type':'BURST',
                    'footprint':foot,'full_burst_id':'064_136231_IW2','subswath':'IW2','burst_index':0,'parent_slc_id':parent,
                    'processing_date':proc,'url':f'https://sentinel1-burst.asf.alaska.edu/{parent}/IW2/VV/0.tiff'})
                bursts.append(b)
        class Provider:
            def search(self,*args,**kwargs):return DiscoveryResult(query=q,processing_aoi=area,products=bursts,catalogue_complete=True,metadata_valid=True,query_kind='BURST')
        d=DiscoveryResult(query=q,processing_aoi=area,products=slc,catalogue_complete=True,metadata_valid=True,query_kind='SLC')
        result=prepare_subset(d,Provider())
        kept={g for stack in result['stacks'] for e in stack['epochs'] for g in e['granule_ids']}
        retained=[p for p in bursts if p.granule_id in kept]
        actual=coverage_fraction(unary_union([shape(p.footprint) for p in retained]),shape(area))
        return {'reproduced':result['subset_status']=='PREPARED_METADATA_ONLY' and actual<.6,
                'status':result['subset_status'],'reported_coverage':[e['target_coverage_fraction'] for e in result['epoch_coverage_checks']],
                'actual_selected_footprint_coverage':actual,'discarded':result['discarded'],'kept_granules':sorted(kept)}
    probe('R12_DISCARDED_BURST_COVERAGE',duplicate_coverage)
    def proc_tree():
        if os.name!='posix':return {'not_run':'POSIX isolated test only'}
        from insar_monitor.multiburst_runner import _stop
        pidfile=T/'grandchild.pid'
        code="import subprocess,sys,time,pathlib;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']);pathlib.Path(sys.argv[1]).write_text(str(p.pid));time.sleep(30)"
        p=subprocess.Popen([sys.executable,'-c',code,str(pidfile)],start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            until=time.monotonic()+3
            while not pidfile.exists() and time.monotonic()<until:time.sleep(.01)
            if not pidfile.exists():raise RuntimeError('synthetic child did not start')
            pid=int(pidfile.read_text());_stop(p);time.sleep(.03)
            try:os.kill(pid,0);alive=True
            except ProcessLookupError:alive=False
            return {'reproduced':alive,'parent_returncode':p.returncode,'grandchild_still_alive_after_stop':alive,'test_cleanup':'own process group killed in finally'}
        finally:
            try:os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            p.wait(timeout=2)
    probe('R13_DESCENDANT_PROCESS_SURVIVES',proc_tree)
    def optimized_assert():
        # Compile the actual parser module in optimized mode, no main(), no network.
        text=(ROOT/'scripts/check_calern_troposphere.py').read_text();contexts=[]
        # 288 five-minute records carrying the wrong station.
        row=lambda i:f'WRONG 19:222:{i*300:05d} '+' '.join(['1']*10)
        doc='+TROP/SOLUTION\n'+'\n'.join(row(i) for i in range(288))+'\n-TROP/SOLUTION'
        outcomes=[]
        for opt in (0,1):
            ns={'__name__':'review_module','__file__':str(ROOT/'scripts/check_calern_troposphere.py')}
            exec(compile(text,'check_calern_troposphere.py','exec',optimize=opt),ns)
            try:arr=ns['parse'](doc,222);outcomes.append({'optimize':opt,'accepted_rows':len(arr)})
            except Exception as e:outcomes.append({'optimize':opt,'error':type(e).__name__})
        return {'reproduced':'error' in outcomes[0] and outcomes[1].get('accepted_rows')==288,'outcomes':outcomes,'expected':'Input rejection must not depend on -O'}
    probe('R14_ASSERT_GUARDS_OPTIMIZED',optimized_assert)
    def destructive_cli_output():
        from m02_helpers import write_safe
        from insar_monitor.cli import main
        safe=write_safe(T/'cli');manifest=safe/'manifest.safe';before=manifest.read_bytes()
        with patch.object(sys,'argv',['insar-monitor','validate-safe',str(safe),'--output',str(manifest)]):main()
        after=manifest.read_bytes()
        return {'reproduced':before!=after and after.lstrip().startswith(b'{'),
                'source_manifest_overwritten_by_json':before!=after,'original_bytes':len(before),'replacement_bytes':len(after),
                'report_status':json.loads(after)['status']}
    probe('R15_CLI_OVERWRITES_INPUT',destructive_cli_output)
    def cdse_publish_race():
        output=T/'race.zip';data=zip_bytes();other=b'EXISTING_CONCURRENT_RESULT_TEST_ONLY'
        def handle(r):
            output.write_bytes(other)
            return httpx.Response(200,headers={'content-type':'application/zip','content-length':str(len(data))},content=data)
        c=CdseClient(client=httpx.Client(transport=httpx.MockTransport(handle)),credentials=CdseCredentials(token='TEST_ONLY'),settings=DownloadSettings(reserve_free_bytes=0))
        try:result=c.download_burst(BURST_ID,output,validate_catalogue=False)
        finally:c.client.close()
        return {'reproduced':os.name=='posix' and output.read_bytes()==data,'platform':os.name,
                'existing_destination_during_transfer_overwritten':output.read_bytes()!=other,'status':result['status']}
    probe('R16_CDSE_PUBLISH_OVERWRITES',cdse_publish_race)
    def timezones():
        if not hasattr(time,'tzset'):return {'not_run':'POSIX tzset required'}
        old=os.environ.get('TZ');out={}
        try:
            for zone in ('UTC','Europe/Kyiv'):
                os.environ['TZ']=zone;time.tzset();out[zone]=datetime.fromisoformat('2019-08-10T04:00:00').timestamp()
        finally:
            if old is None:os.environ.pop('TZ',None)
            else:os.environ['TZ']=old
            time.tzset()
        return {'reproduced':out['UTC']!=out['Europe/Kyiv'],'same_naive_time_epoch_seconds':out,
                'qualification':'The exact expression used in two scripts is timezone-dependent for naive input. Missing helper SCENES prevents asserting those retained inputs were naive.'}
    probe('R17_NAIVE_ORBIT_GUESS',timezones)

output=Path(sys.argv[2]) if len(sys.argv)>2 else Path('review_probes.json')
output.write_text(json.dumps({'scope':'OFFLINE_SYNTHETIC_CONTRACT_PROBES_NOT_SCIENTIFIC_VALIDATION','repo':str(ROOT),'results':RESULTS},ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'count':len(RESULTS),'reproduced':sum(r.get('reproduced',False) for r in RESULTS),'probe_errors':[r for r in RESULTS if 'probe_error' in r]},ensure_ascii=False,indent=2))
