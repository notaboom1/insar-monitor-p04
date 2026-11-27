"""Local controlled metadata intervention, never a production SAFE correction."""
from pathlib import Path
from zipfile import ZipFile
import copy,json,sys,subprocess,time,hashlib
import xml.etree.ElementTree as ET
import numpy as np
REPO=Path(__file__).resolve().parents[1];BASE=REPO/'work/paris-validation/calern-metadata-search'
sys.path.insert(0,str(REPO/'src'))
from insar_monitor.diagnostic_helpers import load_tracked_helper
from insar_monitor.sample_equality import _envi

def semantic(node):
    return [node.tag,(node.text or '').strip(),dict(node.attrib),[semantic(c) for c in node]]

def main():
    global m
    m=load_tracked_helper(REPO, "scripts/helpers/run_calern_tops_deramp.py")
    out=REPO/'work/cx14';out.mkdir(exist_ok=False)
    stage=REPO.parent/'x14';stage.mkdir(exist_ok=False)
    cdse=BASE/'downloads/cdse-calern-burst-pair-2019-08/2019-08-22-burst-187128-IW1-VV.zip'
    asf=BASE/'downloads/asf-calern-phase-2019-08-22-burst-187128/2019-08-22-burst-187128-IW1-VV.zip'
    hashes={str(p):m.digest(p) for p in (cdse,asf)}
    with ZipFile(asf) as z:
        manifest=ET.fromstring(z.read(next(n for n in z.namelist() if n.endswith('/manifest.safe'))))
        annotation=ET.fromstring(z.read(next(n for n in z.namelist() if '/annotation/' in n and '/calibration/' not in n and n.endswith('.xml'))))
    period=next(e for e in manifest.iter() if e.tag.rsplit('}',1)[-1]=='acquisitionPeriod')
    replacements={e.tag.rsplit('}',1)[-1]:e.text for e in period if e.tag.rsplit('}',1)[-1] in ('startTime','stopTime')}
    report=dict(status='FAILED',scientific_readiness='NOT_VALIDATED',scope='Controlled copies with deliberate metadata interventions; no physical accuracy claim',network_nodes=[],input_sha256=hashes,variants=[],limits=dict(max_native_seconds_per_variant=180,total_staged_bytes_under=1024**3))
    start=time.monotonic()
    try:
        for label,change_time,change_dc in (('time_only',True,False),('dc_only',False,True),('both',True,True)):
            short=stage/label;short.mkdir();source=m.stage(cdse,short);safe=source.parent
            ann=next((safe/'annotation').glob('*.xml'));tree=ET.parse(ann);root=tree.getroot();before=semantic(root)
            original_dc=copy.deepcopy(root.find('dopplerCentroid/dcEstimateList'))
            if change_dc:
                parent=root.find('dopplerCentroid');old=parent.find('dcEstimateList');index=list(parent).index(old)
                parent.remove(old);parent.insert(index,copy.deepcopy(annotation.find('dopplerCentroid/dcEstimateList')))
                tree.write(ann,encoding='utf-8',xml_declaration=True)
            tree=ET.parse(source);period_local=next(e for e in tree.iter() if e.tag.rsplit('}',1)[-1]=='acquisitionPeriod')
            if change_time:
                for e in period_local:
                    key=e.tag.rsplit('}',1)[-1]
                    if key in replacements:e.text=replacements[key]
            # Update only annotation checksum bookkeeping if that data object declares it.
            if change_dc:
                for obj in tree.iter():
                    if obj.tag.rsplit('}',1)[-1]!='dataObject':continue
                    locations=[e.attrib.get('href','') for e in obj.iter() if e.tag.rsplit('}',1)[-1]=='fileLocation']
                    if not any(p.replace('./','').replace('\\','/')=='annotation/'+ann.name for p in locations):continue
                    for e in obj.iter():
                        if e.tag.rsplit('}',1)[-1]=='byteStream':e.set('size',str(ann.stat().st_size))
                        if e.tag.rsplit('}',1)[-1]=='checksum':
                            if e.attrib.get('checksumName','').upper()!='MD5':raise ValueError('Unexpected checksum scheme')
                            e.text=hashlib.md5(ann.read_bytes()).hexdigest()
            if change_dc or change_time:tree.write(source,encoding='utf-8',xml_declaration=True)
            # Semantic control: restoring the single changed list recovers original annotation.
            check=ET.parse(ann).getroot()
            if change_dc:
                p=check.find('dopplerCentroid');old=p.find('dcEstimateList');idx=list(p).index(old);p.remove(old);p.insert(idx,original_dc)
            assert semantic(check)==before
            tiff=next((safe/'measurement').glob('*.tiff'));original_safe=next((REPO/'work/ct14/4').glob('*.SAFE'));original_tiff=next((original_safe/'measurement').glob('*.tiff'))
            assert m.digest(tiff)==m.digest(original_tiff)
            folder=out/label;folder.mkdir();graph=folder/'graph.xml';m.graph(graph,source,folder/'deramped.dim')
            home=BASE/'tops-deramp-20261014/snap-home'
            with (folder/'snap.log').open('xb') as log:
                p=subprocess.run([str(m.GPT),'-J-Xmx2G','-J-Dhttp.proxyHost=127.0.0.1','-J-Dhttp.proxyPort=9','-J-Dhttps.proxyHost=127.0.0.1','-J-Dhttps.proxyPort=9','-J-Duser.home='+str(home),'-J-Dsnap.userdir='+str(home/'.snap'),str(graph),'-c','256M','-q','2'],cwd=folder,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=180)
            if p.returncode:raise RuntimeError('Native controlled run failed: '+label)
            comparisons={}
            for target,ref in (('original_cdse',REPO/'work/ct14/4/deramped.data'),('original_asf',REPO/'work/cpd14/deramped.data')):
                rows={}
                for name in ('i_IW1_VV','q_IW1_VV','derampDemodPhase'):
                    a,_=_envi(ref/(name+'.img'),allow_float32=True);b,_=_envi(folder/'deramped.data'/(name+'.img'),allow_float32=True)
                    rows[name]=dict(exact_mismatches=int(np.count_nonzero(a!=b)),max_absolute_difference=float(np.max(abs(a.astype(float)-b.astype(float)))))
                comparisons[target]=rows
            report['variants'].append(dict(label=label,changed_acquisition_start_stop=change_time,changed_only_dc_table=change_dc,measurement_sha256=m.digest(tiff),graph_sha256=m.digest(graph),annotation_sha256=m.digest(ann),manifest_sha256=m.digest(source),comparisons=comparisons))
            print('Completed',label,flush=True)
        assert hashes=={str(p):m.digest(p) for p in (cdse,asf)}
        report['status']='THREE_CONTROLLED_METADATA_INTERVENTIONS_COMPLETED_NOT_SCIENTIFIC_ACCEPTANCE'
    except Exception as e:report.update(error_type=type(e).__name__,error=str(e))
    report.update(elapsed_seconds=time.monotonic()-start,script_sha256=m.digest(Path(__file__)),limitations=['These deliberately changed metadata copies are controlled experiments, not repaired production products.','One burst and installed native SNAP version; not a general provider or SAR-processor claim.'])
    (out/'metadata-isolation.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:report.get(k) for k in ('status','error')}))
    if report['status']=='FAILED':raise SystemExit(1)

if __name__=='__main__':main()
