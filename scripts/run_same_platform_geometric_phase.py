"""Local Jan-01/Jan-13 geometry-phase control; no acquisition operators."""
import json
import argparse
import os
import time
from pathlib import Path
from xml.etree import ElementTree as ET
import run_same_platform_snap_control as control
from insar_monitor.artifact_helpers import validate_dimap, stage_key

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope",choices=("aoi","overlap"),default="aoi")
    parser.add_argument("--orbit-degree",choices=(3,5),type=int,default=3)
    parser.add_argument("--original-reference-eof",action="store_true")
    args=parser.parse_args()
    region="10950,780,600,210" if args.scope=="aoi" else "10939,1350,631,350"
    prior = control.control / "snap-v4"
    evidence = json.loads((prior/"aoi-patch-diagnostics.json").read_text(encoding="utf-8"))
    for path, expected in evidence["evidence_sha256"].items():
        if control.file_sha256(Path(path)) != expected:
            raise ValueError("Retained AOI evidence changed")
    tree = ET.parse(prior/"back-geocoding-aoi.xml")
    reference = tree.find("node[@id='Reference']/parameters/file").text
    secondary = tree.find("node[@id='Secondary']/parameters/file").text
    params = {p.tag:p.text for p in tree.find("node[@id='BackGeocoding']/parameters")}
    params["disableReramp"] = "false"
    control.root = control.control / ("snap-v5-geometric-phase" if args.scope=="aoi" else "snap-v6-overlap-phase")
    if args.orbit_degree==5:
        if args.scope!="aoi":
            raise ValueError("Degree-five sensitivity is limited to retained AOI")
        control.root=control.control/"snap-v7-orbit-degree5"
    if args.original_reference_eof:
        if args.scope!="aoi" or args.orbit_degree!=5:
            raise ValueError("Original-reference EOF control requires degree-five AOI scope")
        control.root=control.control/"snap-v9-both-original-eof-relative-paths"
    control.root.mkdir(exist_ok=False)
    reference_copy=None
    if args.original_reference_eof:
        original=Path(reference)
        orbit_report=control.repo/"work/precise-orbit-provenance-0df401101f3e4dc7beecc574b93805ae"
        eof=orbit_report/"S1B_OPER_AUX_POEORB_OPOD_20210318T200946_V20201231T225942_20210102T005942.EOF"
        target=control.root/"reference-original-eof.dim"
        reference_copy=control.inject_original_eof(original,target,eof)
        metadata=ET.parse(target)
        # Preserve raw arrays at their original location when relocating metadata.
        for node in metadata.iter():
            if "href" in node.attrib:
                relative=Path(node.attrib["href"])
                resolved=(original.parent/relative).resolve()
                if not resolved.is_relative_to(original.parent.resolve()) or not resolved.is_file():
                    raise ValueError("Unexpected retained DIMAP data reference")
                node.attrib["href"]=os.path.relpath(resolved,target.parent).replace("\\","/")
        metadata.write(target,encoding="utf-8",xml_declaration=True)
        reference_copy["new_dimap_sha256"]=control.file_sha256(target)
        reference=str(target)
    dem = params["externalDEMFile"]
    ifg = {"subtractFlatEarthPhase":"true", "outputFlatEarthPhase":"true", "subtractTopographicPhase":"true", "outputTopoPhase":"true", "includeCoherence":"false", "demName":"External DEM", "externalDEMFile":dem, "externalDEMNoDataValue":-32768, "externalDEMApplyEGM":"true", "orbitDegree":3, "srpPolynomialDegree":5, "srpNumberPoints":501}
    ifg["orbitDegree"]=args.orbit_degree
    nodes = [("Reference","Read",[],{"file":reference}), ("Secondary","Read",[],{"file":secondary}), ("BackGeocoding","Back-Geocoding",["Reference","Secondary"],params), ("StackCrop","Subset",["BackGeocoding"],{"region":region,"copyMetadata":"true"}), ("StackWrite","Write",["StackCrop"],{"file":str(control.root/"reramped-aoi.dim"),"formatName":"BEAM-DIMAP"}), ("Interferogram","Interferogram",["BackGeocoding"],ifg), ("PhaseCrop","Subset",["Interferogram"],{"region":region,"copyMetadata":"true"}), ("PhaseWrite","Write",["PhaseCrop"],{"file":str(control.root/"corrected-ifg-aoi.dim"),"formatName":"BEAM-DIMAP"})]
    path = control.root / "geometric-phase.xml"
    control.graph(path,nodes)
    result={"status":"FAILED","scientific_readiness":"NOT_VALIDATED","network_nodes":[],"graph_sha256":control.file_sha256(path),"input_sha256":{p:control.file_sha256(Path(p)) for p in (reference,secondary,dem)},"scope":"LOCAL_GEOMETRIC_PHASE_DIAGNOSTIC_NOT_PRODUCTION_P1_2","point_scope":args.scope,"region_xywh":[int(x) for x in region.split(",")]}
    result["reference_original_eof_metadata_copy"]=reference_copy
    try:
        started_ns = time.time_ns()
        result["execution"]=control.run(path,control.root/"geometric-phase.log",time.monotonic()+900)
        result["artifact_sha256"] = {}
        for name, prefixes in (("reramped-aoi.dim", ("i_", "q_")),
                               ("corrected-ifg-aoi.dim", ("i_ifg_", "q_ifg_", "fep_", "topo_"))):
            result["artifact_sha256"].update(validate_dimap(control.root/name, prefixes, started_ns=started_ns, expected_shape=(int(region.split(",")[3]), int(region.split(",")[2]))))
        result["output_sha256"] = {name: control.file_sha256(control.root/name) for name in ("reramped-aoi.dim", "corrected-ifg-aoi.dim")}
        if any(control.file_sha256(Path(p)) != expected for p, expected in result["input_sha256"].items()):
            raise ValueError("Stage input changed during execution")
        result["stage_key"] = stage_key(path, result["input_sha256"])
        result["status"]="GEOMETRIC_PHASE_CONTROL_COMPLETED_NOT_PHASE_ACCEPTED"
    except Exception as error:
        result["status"] = "FAILED"
        result["error"]=str(error)
    control.atomic_json(control.root/"execution.json",result)
    print(json.dumps(result))
    if result["status"]=="FAILED":
        raise SystemExit(1)

if __name__ == "__main__":
    main()
