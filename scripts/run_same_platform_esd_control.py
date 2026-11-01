"""Bounded local ESD control on retained original-EOF pair; not acceptance."""
import argparse
import json
import time
from pathlib import Path
from xml.etree import ElementTree as ET
import run_same_platform_snap_control as control

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--estimator",choices=("Periodogram","Average"),default="Periodogram")
    estimator=parser.parse_args().estimator
    prior=control.control/"snap-v9-both-original-eof-relative-paths"
    report=json.loads((prior/"execution.json").read_text(encoding="utf-8"))
    if report["status"]!="GEOMETRIC_PHASE_CONTROL_COMPLETED_NOT_PHASE_ACCEPTED":
        raise ValueError("Required local control incomplete")
    for path,expected in report["input_sha256"].items():
        if control.file_sha256(Path(path))!=expected:
            raise ValueError("Retained input changed")
    tree=ET.parse(prior/"geometric-phase.xml")
    nodes=[]
    for label in ("Reference","Secondary","BackGeocoding"):
        node=tree.find("node[@id='"+label+"']")
        params={p.tag:p.text for p in node.find("parameters")}
        sources=[] if label!="BackGeocoding" else ["Reference","Secondary"]
        nodes.append((label,node.findtext("operator"),sources,params))
    control.root=control.control/("snap-v10-esd-control" if estimator=="Periodogram" else "snap-v11-esd-average-control")
    control.root.mkdir(exist_ok=False)
    # Smaller bounded search windows are diagnostic settings, not acceptance criteria.
    params={"fineWinWidthStr":"128","fineWinHeightStr":"128","fineWinAccAzimuth":"8","fineWinAccRange":"8","fineWinOversampling":"32","xCorrThreshold":"0.1","cohThreshold":"0.3","numBlocksPerOverlap":"10","esdEstimator":"Periodogram","weightFunc":"Inv Quadratic","temporalBaselineType":"Number of images","maxTemporalBaseline":"4","integrationMethod":"L1 and L2","doNotWriteTargetBands":"false","useSuppliedRangeShift":"false","useSuppliedAzimuthShift":"false"}
    params["esdEstimator"]=estimator
    nodes.extend([("ESD","Enhanced-Spectral-Diversity",["BackGeocoding"],params),("Crop","Subset",["ESD"],{"region":"10950,780,600,210","copyMetadata":"true"}),("Write","Write",["Crop"],{"file":str(control.root/"esd-aoi.dim"),"formatName":"BEAM-DIMAP"})])
    path=control.root/"esd-control.xml"
    control.graph(path,nodes)
    # ESD uses the source name 'source', unlike the generic sourceProduct nodes.
    graph=ET.parse(path)
    graph.find("node[@id='ESD']/sources/sourceProduct").tag="source"
    graph.write(path,encoding="utf-8",xml_declaration=True)
    result={"status":"FAILED","scientific_readiness":"NOT_VALIDATED","input_sha256":report["input_sha256"],"network_nodes":[],"graph_sha256":control.file_sha256(path),"esd_parameters":params,"scope":"LOCAL_ESD_DIAGNOSTIC_NOT_PRODUCTION_P1_2","limits":{"seconds":900,"output_bytes":1024**3,"minimum_free_disk_bytes":512*1024**2}}
    try:
        result["execution"]=control.run(path,control.root/"esd-control.log",time.monotonic()+900)
        result["status"]="LOCAL_ESD_CONTROL_COMPLETED_NOT_ACCEPTED_COREGISTRATION"
        result["output_dimap_sha256"]=control.file_sha256(control.root/"esd-aoi.dim")
    except Exception as error:
        result["status"]="FAILED"
        result["error"]=str(error)
    control.atomic_json(control.root/"execution.json",result)
    print(json.dumps(result))
    if result["status"]=="FAILED":
        raise SystemExit(1)

if __name__=="__main__":
    main()
