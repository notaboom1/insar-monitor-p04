"""Offline upstream burst2safe assembly of two same-provider adjacent burst pairs."""
from pathlib import Path
import json,subprocess,os,hashlib,time
import xml.etree.ElementTree as ET
import sys
REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'src'))
from insar_monitor.diagnostic_helpers import load_tracked_helper
from insar_monitor.sample_equality import compare_assembled_to_burst_sources
OUT=REPO/"work/cb314"
def main():
    global m
    m=load_tracked_helper(REPO, "scripts/helpers/run_calern_tops_deramp.py")
    OUT.mkdir(exist_ok=False)
    report=dict(status="FAILED",scientific_readiness="NOT_VALIDATED",network_requests=0,scope="THREE_BURSTS_PER_DATE_MIXED_ASF_CDSE_WITH_ORIGINAL_PARENT_METADATA",epochs=[])
    receipt=json.loads((m.ROOT/"downloads/asf-parent-metadata/receipt.json").read_text())
    try:
        for i,date in enumerate(("2019-08-10","2019-08-22")):
            meta=next(e for e in receipt["products"] if e["date"]==date);xml=Path(meta["path"])
            assert m.digest(xml)==meta["sha256"]
            package=ET.parse(xml).getroot()
            parent_product=next(e.find("content") for e in package.find("metadata") if e.tag=="product" and e.findtext("swath")=="IW1" and e.findtext("polarisation")=="VV")
            original=parent_product.findall("swathTiming/burstList/burst")
            inputs={};source_paths=[]
            for j,idx in enumerate(((0,1,2),(3,4,5))[i]):
                safe=next(((REPO/"work/ct14"/str(idx)) if idx!=5 else REPO.parent/"ct14-asf").glob("*.SAFE"));ann=next((safe/"annotation").glob("*.xml"))
                local=ET.parse(ann).getroot().find("swathTiming/burstList/burst")
                for key in ("azimuthTime","sensingTime","firstValidSample","lastValidSample"):
                    assert local.findtext(key)==original[6+j].findtext(key),"Parent/index annotation mismatch"
                tiff=next((safe/"measurement").glob("*.tiff"))
                inputs[str(6+j)]={"DATA":str(tiff),"METADATA":str(xml)};source_paths.append(str(tiff))
            tree={meta["parent_product_name"].removesuffix(".SAFE"):{"IW1":{"VV":inputs}}}
            treefile=OUT/f"tree{i}.json";treefile.write_text(json.dumps(tree,indent=2),encoding="utf-8")
            epoch=OUT/str(i);epoch.mkdir();extended="\\\\?\\"+str(epoch.resolve())
            env=os.environ.copy();sar=Path(r"C:\Nick\envs\burst2safe")
            env["PATH"]=str(sar/"Library/bin")+os.pathsep+str(sar)+os.pathsep+env["PATH"]
            with (OUT/f"assembly{i}.log").open("xb") as f:
                proc=subprocess.run([str(sar/"python.exe"),str(REPO/"scripts/run_local2safe_offline.py"),str(treefile),extended],stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,env=env,timeout=300)
            if proc.returncode:raise RuntimeError("Offline assembly failed; inspect assembly log")
            safes=list(epoch.glob("*.SAFE"));assert len(safes)==1
            report["epochs"].append(dict(date=date,safe=str(safes[0]),parent_metadata_sha256=meta["sha256"],source_tiffs=source_paths,providers=["CDSE","CDSE","ASF" if i==1 else "CDSE"]))
            equality=compare_assembled_to_burst_sources(next((safes[0]/"measurement").glob("*.tiff")),[Path(p) for p in source_paths])
            assert equality["mismatching_complex_samples"]==0
            report["epochs"][-1]["sample_equality"]=equality
            print("Assembled",date,flush=True)
        report["status"]="TWO_THREE_BURST_SAFES_ASSEMBLED_AND_SOURCE_SAMPLES_EXACT"
        (OUT/"sample-equality.json").write_text(json.dumps([e["sample_equality"] for e in report["epochs"]],indent=2),encoding="utf-8")
    except Exception as exc:report.update(error_type=type(exc).__name__,error=str(exc))
    (OUT/"execution.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"status":report["status"],"error":report.get("error")}))
    return 1 if report["status"]=="FAILED" else 0
if __name__=="__main__":raise SystemExit(main())
