"""Resume only local back-geocoding from hash-verified retained read outputs."""
import json
import time
from pathlib import Path
from xml.etree import ElementTree as ET
import run_same_platform_snap_control as control
from insar_monitor.artifact_helpers import validate_dimap, stage_key

def main():
    previous = control.root
    evidence = json.loads((previous / "execution.json").read_text(encoding="utf-8"))
    equality = json.loads((previous / "source-equality.json").read_text(encoding="utf-8"))
    if equality["mismatching_complex_samples"] != 0:
        raise ValueError("Retained read sample comparison failed")
    for path, expected in equality["input_sha256"].items():
        if control.file_sha256(Path(path)) != expected:
            raise ValueError("Retained read arrays changed")
    secondary = previous / "secondary-eof.dim"
    if control.file_sha256(secondary) != evidence["orbit_metadata_copy"]["new_dimap_sha256"]:
        raise ValueError("Retained orbit metadata changed")
    for path, expected in evidence["terrain_sha256"].items():
        if control.file_sha256(Path(path)) != expected:
            raise ValueError("Cached terrain changed")
    control.root = control.control / "snap-v4"
    control.root.mkdir(exist_ok=False)
    graph = ET.parse(previous / "back-geocoding-aoi.xml")
    params = graph.find("node[@id='BackGeocoding']/parameters")
    params.remove(params.find("externalDEMApplyEGM"))
    graph.find("node[@id='Write']/parameters/file").text = str(control.root / "back-geocoded-aoi.dim")
    path = control.root / "back-geocoding-aoi.xml"
    graph.write(path, encoding="utf-8", xml_declaration=True)
    result = {"status":"FAILED", "scientific_readiness":"NOT_VALIDATED", "reused_read_evidence":str(previous / "execution.json"), "source_equality_sha256":control.file_sha256(previous / "source-equality.json"), "graph_sha256":control.file_sha256(path), "scope":"LOCAL_SAME_PLATFORM_AOI_DIAGNOSTIC_NOT_P1_2", "network_nodes":[]}
    try:
        started_ns = time.time_ns()
        result["execution"] = control.run(path, control.root / "back-geocoding.log", time.monotonic()+900)
        result["artifact_sha256"] = validate_dimap(control.root / "back-geocoded-aoi.dim", ("i_", "q_"), started_ns=started_ns)
        result["output_sha256"] = control.file_sha256(control.root / "back-geocoded-aoi.dim")
        result["stage_key"] = stage_key(path, {"source_equality": result["source_equality_sha256"], "prior_execution": control.file_sha256(previous / "execution.json")})
        result["status"] = "BACK_GEOCODING_COMPLETED_NOT_PHASE_ACCEPTED"
    except Exception as error:
        result["status"] = "FAILED"
        result["error"] = str(error)
    control.atomic_json(control.root / "execution.json",result)
    print(json.dumps(result))
    if result["status"] == "FAILED":
        raise SystemExit(1)

if __name__ == "__main__":
    main()
