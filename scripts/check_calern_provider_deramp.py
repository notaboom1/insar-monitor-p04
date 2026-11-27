"""Bounded same-burst provider TOPS deramp check with original annotations."""
from pathlib import Path
import json,sys,subprocess,time,shutil
import numpy as np
REPO=Path(__file__).resolve().parents[1]
BASE=REPO/'work/paris-validation/calern-metadata-search'
sys.path.insert(0,str(REPO/'src'))
from insar_monitor.diagnostic_helpers import require_tracked_helper
from insar_monitor.sample_equality import _envi

def main():
    require_tracked_helper(REPO, "scripts/helpers/run_calern_tops_deramp.py")
    raise RuntimeError("BLOCKED: tracked provider deramp helper has not been supplied")
    out=REPO/'work/cpd14';out.mkdir(exist_ok=False)
    short=REPO.parent/'cp14-asf';short.mkdir(exist_ok=False)
    source=BASE/'downloads/asf-calern-phase-2019-08-22-burst-187128/2019-08-22-burst-187128-IW1-VV.zip'
    raw=json.loads((REPO/'work/cp14/provider-phase-equivalence.json').read_text());assert raw['status']=='EXACT_SAME_BURST_PROVIDER_IQ_AND_PHASE_EQUIVALENCE'
    expected=next(p['archive_sha256'] for p in raw['inputs'] if Path(p['archive_path'])==source)
    assert m.digest(source)==expected
    manifest=m.stage(source,short);graph=out/'graph.xml';m.graph(graph,manifest,out/'deramped.dim')
    home=BASE/'tops-deramp-20261014/snap-home';start=time.monotonic()
    report=dict(status='FAILED',scientific_readiness='NOT_VALIDATED',input_archive_sha256=expected,graph_sha256=m.digest(graph),limits=dict(seconds=180,output_bytes=512*1024**2),network_nodes=[])
    proc=None
    try:
        with (out/'snap.log').open('xb') as f:
            proc=subprocess.Popen([str(m.GPT),'-J-Xmx2G','-J-Dhttp.proxyHost=127.0.0.1','-J-Dhttp.proxyPort=9','-J-Dhttps.proxyHost=127.0.0.1','-J-Dhttps.proxyPort=9','-J-Duser.home='+str(home),'-J-Dsnap.userdir='+str(home/'.snap'),str(graph),'-c','256M','-q','2'],cwd=out,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT)
            while proc.poll() is None:
                if time.monotonic()-start>180 or sum(p.stat().st_size for p in out.rglob('*') if p.is_file())>512*1024**2 or shutil.disk_usage(out).free<1024**3:raise RuntimeError('Local resource bound')
                time.sleep(1)
            if proc.returncode:raise RuntimeError('Native deramp failed; see retained log')
        reference=REPO/'work/ct14/4/deramped.data';new=out/'deramped.data';bands={};arrays=[]
        for name in ('i_IW1_VV','q_IW1_VV','derampDemodPhase'):
            a,_=_envi(reference/(name+'.img'),allow_float32=True);b,_=_envi(new/(name+'.img'),allow_float32=True)
            assert a.shape==b.shape==(1498,800)
            bands[name]=dict(compared_samples=int(a.size),exact_mismatches=int(np.count_nonzero(a!=b)),max_absolute_difference=float(np.max(abs(a.astype(float)-b.astype(float)))),reference_sha256=m.digest(reference/(name+'.img')),asf_sha256=m.digest(new/(name+'.img')))
            arrays.append((a.astype(float),b.astype(float)))
        ca=arrays[0][0]+1j*arrays[1][0];cb=arrays[0][1]+1j*arrays[1][1];mask=np.isfinite(ca)&np.isfinite(cb)&(abs(ca)>0)&(abs(cb)>0)
        phase=np.angle(cb[mask]*np.conj(ca[mask]))
        report.update(status='SAME_BURST_NATIVE_DERAMP_EXACT_EQUIVALENCE' if all(v['exact_mismatches']==0 for v in bands.values()) else 'SAME_BURST_DERAMP_DIFFERENCE_MEASURED_NOT_ACCEPTED',bands=bands,phase_support=int(mask.sum()),max_absolute_wrapped_phase_difference_radians=float(np.max(abs(phase))),phase_rms_radians=float(np.sqrt(np.mean(phase*phase))),output_dimap_sha256=m.digest(out/'deramped.dim'))
        assert m.digest(source)==expected
    except Exception as exc:report.update(error_type=type(exc).__name__,error=str(exc))
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
        report.update(elapsed_seconds=time.monotonic()-start,exit_code=None if proc is None else proc.returncode)
        report['limitations']=['One 800x1498 same-burst crop, original provider annotations; not mixed-burst full-stack phase accuracy.','No new acquisition, geometry/ESD or geodetic phase truth in this check.']
        (out/'provider-deramp.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:report.get(k) for k in ('status','max_absolute_wrapped_phase_difference_radians','exit_code','error_type')}))
    if report['status']=='FAILED':raise SystemExit(1)

if __name__=='__main__':main()
