"""Compare provider measurements through approved offline burst2safe metadata path."""
from pathlib import Path
import sys,json,os,subprocess,time
import xml.etree.ElementTree as ET
import numpy as np
import tifffile
REPO=Path(__file__).resolve().parents[1];BASE=REPO/'work/paris-validation/calern-metadata-search'
sys.path.insert(0,str(REPO/'src'))
from insar_monitor.diagnostic_helpers import load_tracked_helper
from insar_monitor.sample_equality import _envi

def main():
    global m
    m=load_tracked_helper(REPO, "scripts/helpers/run_calern_tops_deramp.py")
    out=REPO/'work/cpc14';out.mkdir(exist_ok=False)
    receipt=json.loads((BASE/'downloads/asf-parent-metadata/receipt.json').read_text())
    meta=next(p for p in receipt['products'] if p['date']=='2019-08-22');xml=Path(meta['path']);assert m.digest(xml)==meta['sha256']
    source_safes=[next((REPO/'work/ct14/4').glob('*.SAFE')),next((REPO.parent/'cp14-asf').glob('*.SAFE'))]
    original=ET.parse(xml).getroot()
    parent=next(e.find('content') for e in original.find('metadata') if e.tag=='product' and e.findtext('swath')=='IW1' and e.findtext('polarisation')=='VV')
    burst=parent.findall('swathTiming/burstList/burst')[7]
    report=dict(status='FAILED',scientific_readiness='NOT_VALIDATED',network_nodes=[],parent_metadata_sha256=meta['sha256'],providers=[])
    derived=[];raws=[];start=time.monotonic()
    try:
        for label,safe in zip(('CDSE','ASF'),source_safes):
            local=ET.parse(next((safe/'annotation').glob('*.xml'))).getroot().find('swathTiming/burstList/burst')
            for key in ('azimuthTime','sensingTime','firstValidSample','lastValidSample'):assert local.findtext(key)==burst.findtext(key)
            tiff=next((safe/'measurement').glob('*.tiff'));folder=out/label;folder.mkdir()
            tree={meta['parent_product_name'].removesuffix('.SAFE'):{'IW1':{'VV':{'7':{'DATA':str(tiff),'METADATA':str(xml)}}}}}
            treefile=folder/'tree.json';treefile.write_text(json.dumps(tree),encoding='utf-8')
            sar=Path(r'C:\Nick\envs\burst2safe');env=os.environ.copy();env['PATH']=str(sar/'Library/bin')+os.pathsep+str(sar)+os.pathsep+env['PATH']
            with (folder/'assembly.log').open('xb') as log:
                p=subprocess.run([str(sar/'python.exe'),str(REPO/'scripts/run_local2safe_offline.py'),str(treefile),'\\\\?\\'+str(folder.resolve())],env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=240)
            if p.returncode:raise RuntimeError('Offline assembly failed for '+label)
            generated=next(folder.glob('*.SAFE'));measurement=next((generated/'measurement').glob('*.tiff'))
            with tifffile.TiffFile(tiff) as f:a=f.pages[0].asarray()
            with tifffile.TiffFile(measurement) as f:b=f.pages[0].asarray()
            assert a.shape==b.shape==(1498,21928) and np.array_equal(a,b)
            raws.append(m.digest(tiff));del a,b
            graph=folder/'deramp.xml';m.graph(graph,generated/'manifest.safe',folder/'deramped.dim')
            home=BASE/'tops-deramp-20261014/snap-home'
            with (folder/'snap.log').open('xb') as log:
                p=subprocess.run([str(m.GPT),'-J-Xmx2G','-J-Dhttp.proxyHost=127.0.0.1','-J-Dhttp.proxyPort=9','-J-Dhttps.proxyHost=127.0.0.1','-J-Dhttps.proxyPort=9','-J-Duser.home='+str(home),'-J-Dsnap.userdir='+str(home/'.snap'),str(graph),'-c','256M','-q','2'],cwd=folder,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=180)
            if p.returncode:raise RuntimeError('Canonical native deramp failed for '+label)
            bands={};values=[]
            for name in ('i_IW1_VV','q_IW1_VV','derampDemodPhase'):
                path=folder/'deramped.data'/(name+'.img');array,header=_envi(path,allow_float32=True);values.append(array.astype(float));bands[name]=dict(sha256=m.digest(path),header_sha256=m.digest(header))
            derived.append(values)
            report['providers'].append(dict(provider=label,source_tiff=str(tiff),source_tiff_sha256=raws[-1],all_complex_samples_compared=1498*21928,assembly_mismatches=0,output_dimap_sha256=m.digest(folder/'deramped.dim'),bands=bands,tree_sha256=m.digest(treefile),graph_sha256=m.digest(graph)))
        comparison={}
        for name,a,b in zip(('i','q','derampDemodPhase'),derived[0],derived[1]):
            comparison[name]=dict(compared_samples=int(a.size),exact_mismatches=int(np.count_nonzero(a!=b)),max_absolute_difference=float(np.max(abs(a-b))))
        report.update(status='CANONICAL_BURST2SAFE_PROVIDER_DERAMP_EXACT_EQUIVALENCE' if all(x['exact_mismatches']==0 for x in comparison.values()) else 'CANONICAL_DERAMP_DIFFERENCE_NOT_ACCEPTED',comparison=comparison,
            interpretation='Both providers use the same independently acquired original parent XML and exact parent burst index 7 via upstream burst2safe. No complex sample fitting, modification, phase ramp adjustment or tuned tolerance.',
            limitations=['Canonical metadata path only; direct original ASF-vs-CDSE SAFE reader failed phase equivalence and is preserved in cpd14.','One parent/burst and 800x1498 derived crop; not all mixed bursts or geodetic/ESD accuracy acceptance.'])
        assert m.digest(xml)==meta['sha256']
    except Exception as exc:report.update(error_type=type(exc).__name__,error=str(exc))
    report['elapsed_seconds']=time.monotonic()-start
    (out/'canonical-provider-phase.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:report.get(k) for k in ('status','error','comparison')}))
    if report['status']=='FAILED':raise SystemExit(1)

if __name__=='__main__':main()
