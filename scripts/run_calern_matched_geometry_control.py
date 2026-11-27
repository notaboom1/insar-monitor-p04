"""Same retained canonical graph and sources, omitting only ESD for before control."""
from pathlib import Path
import json,sys,time,subprocess,shutil
import xml.etree.ElementTree as ET
import numpy as np
REPO=Path(__file__).resolve().parents[1];BASE=REPO/'work/paris-validation/calern-metadata-search'
sys.path.insert(0,str(REPO/'src'))
from insar_monitor.diagnostic_helpers import load_tracked_helper
from insar_monitor.sample_equality import _envi

def main():
    global m
    m=load_tracked_helper(REPO, "scripts/helpers/run_calern_tops_deramp.py")
    out=REPO/'work/cmg14';out.mkdir(exist_ok=False)
    baseline=json.loads((REPO/'work/ce14/execution.json').read_text());original=REPO/'work/ce14/esd.xml'
    assert m.digest(original)==baseline['graph_sha256']
    inputs={p:m.digest(Path(p)) for p in baseline['input_sha256']};assert inputs==baseline['input_sha256']
    tree=ET.parse(original);root=tree.getroot();esd=root.find("node[@id='ESD']");assert esd is not None
    root.remove(esd);crop=root.find("node[@id='Crop']/sources/sourceProduct");assert crop.attrib['refid']=='ESD';crop.set('refid','Geometry')
    root.find("node[@id='Write']/parameters/file").text=str(out/'geometry-stack.dim')
    graph=out/'geometry.xml';tree.write(graph,encoding='utf-8',xml_declaration=True)
    for label in ('Reference','Secondary'):
        p=Path(root.findtext("node[@id='"+label+"']/parameters/file"));inputs[str(p)]=m.digest(p)
    home=BASE/'tops-deramp-20261014/snap-home';start=time.monotonic();proc=None
    report=dict(status='FAILED',scientific_readiness='NOT_VALIDATED',input_sha256=inputs,source_graph_sha256=m.digest(original),graph_sha256=m.digest(graph),
        changes=['Removed ESD node','Connected Crop directly to Geometry','Changed output path'],network_nodes=[],limits=dict(seconds=240,output_bytes=512*1024**2))
    try:
        with (out/'snap.log').open('xb') as log:
            proc=subprocess.Popen([str(m.GPT),'-J-Xmx2G','-J-Dhttp.proxyHost=127.0.0.1','-J-Dhttp.proxyPort=9','-J-Dhttps.proxyHost=127.0.0.1','-J-Dhttps.proxyPort=9','-J-Duser.home='+str(home),'-J-Dsnap.userdir='+str(home/'.snap'),str(graph),'-c','256M','-q','2'],cwd=out,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
            while proc.poll() is None:
                if time.monotonic()-start>240 or sum(p.stat().st_size for p in out.rglob('*') if p.is_file())>512*1024**2 or shutil.disk_usage(out).free<1024**3:raise RuntimeError('Geometry bound reached')
                time.sleep(1)
            if proc.returncode:raise RuntimeError('Native geometry control failed')
        exact={}
        for band in ('i','q'):
            name=band+'_IW1_VV_mst_10Aug2019.img';a,_=_envi(out/'geometry-stack.data'/name,allow_float32=True);b,_=_envi(REPO/'work/ce14/esd-stack.data'/name,allow_float32=True)
            assert a.shape==b.shape==(2996,800) and np.array_equal(a,b)
            exact[name]=dict(samples=int(a.size),mismatches=0)
        assert inputs=={p:m.digest(Path(p)) for p in inputs}
        report.update(status='MATCHED_CANONICAL_GEOMETRY_BEFORE_CONTROL_COMPLETED',master_exact_equality=exact,output_dimap_sha256=m.digest(out/'geometry-stack.dim'))
    except Exception as e:report.update(error_type=type(e).__name__,error=str(e))
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
        report.update(elapsed_seconds=time.monotonic()-start,exit_code=None if proc is None else proc.returncode)
        (out/'execution.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:report.get(k) for k in ('status','error','elapsed_seconds')}))
    if report['status']=='FAILED':raise SystemExit(1)

if __name__=='__main__':main()
