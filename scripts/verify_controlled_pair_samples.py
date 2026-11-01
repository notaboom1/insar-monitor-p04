"""Exact sample preservation for the new controlled offline assembly."""
import json
import os
import sys
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor.multiburst import prepare_multiburst_pair_request
from insar_monitor.provenance import atomic_json
from insar_monitor.sample_equality import compare_assembled_to_burst_sources

base = repo / "work/controlled-local2safe-v2-20261010/pair-v4"
if os.name == "nt":
    base = Path("\\\\?\\" + str(base.resolve()))
plan = json.loads((repo / "work/kyiv-pilot-2km-january-2021-2burst-subset.json").read_text(encoding="utf-8"))
pair = prepare_multiburst_pair_request(plan, 0, 0, 1, base)
result = {}
for name, request in (("reference", pair.reference), ("secondary", pair.secondary)):
    tree = json.loads((base / (name + "-inputs.json")).read_text(encoding="utf-8"))
    lookup = {scene["granule_id"]: scene for scene in plan["burst_products"]}
    sources = []
    for granule in request.granule_ids:
        scene = lookup[granule]
        sources.append(Path(tree[scene["parent_slc_id"]][scene["subswath"]][scene["polarization"]][str(scene["burst_index"])]["DATA"]))
    measurements = list((base / name).glob("*.SAFE/measurement/*.tiff"))
    if len(measurements) != 1:
        raise RuntimeError("Expected one assembled measurement per epoch")
    result[name] = compare_assembled_to_burst_sources(measurements[0], sources)
    if result[name]["mismatching_complex_samples"]:
        raise RuntimeError("New assembly changed raw samples")
atomic_json(repo / "work/p11-controlled-sample-equality-20261010.json", {
    "status": "PASSED", "epochs": result,
    "complex_samples_compared": sum(item["complex_samples_compared"] for item in result.values()),
    "mismatching_complex_samples": 0, "scientific_readiness": "NOT_VALIDATED"})
print(json.dumps({"status": "PASSED", "complex_samples": sum(item["complex_samples_compared"] for item in result.values())}))
