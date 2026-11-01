"""Separate retained geometry model for the Jan-01/Jan-13 S1B control."""
import json
import re
from pathlib import Path

from check_pilot_aoi_ground_mapping import main as map_aoi

repo = Path(__file__).resolve().parents[1]
base = repo / "work/snap-windows-pair-20261009"
root = repo / "work/same-platform-control-20261011"
source = base / "audit_cross_epoch_official_eof_20261010.py"
target = base / "same_platform_geometry_model_20261011.py"
pair_root = repo / "work/controlled-third-epoch-20261011-73aad3b91d4348a4b71abd94f32aca54"


def main():
    if target.exists():
        raise ValueError("Separate new model script required")
    provenance = json.loads((root/"orbit-provenance.json").read_text(encoding="utf-8"))
    tree = json.loads((pair_root/"pair/secondary-inputs.json").read_text(encoding="utf-8"))
    parent = list(tree.values())[0]["IW2"]["VV"]
    if parent["2"]["METADATA"] != parent["3"]["METADATA"]:
        raise ValueError("Selected same-parent XML was not deduplicated")
    annotation = parent["2"]["METADATA"]
    text = source.read_text(encoding="utf-8")
    replacements = {"sec_parent_a": "Path("+repr(annotation)+")", "sec_parent_b": "Path("+repr(annotation)+")"}
    reference = next((repo/"work/precise-orbit-provenance-0df401101f3e4dc7beecc574b93805ae").glob("S1B*.EOF"))
    replacements["ORBIT_PATHS"] = repr({"reference":str(reference), "secondary":provenance["eof_path"]})
    for name, expression in replacements.items():
        text, count = re.subn(r"(?m)^"+name+r" = .*?$", lambda m: name+" = "+expression, text)
        if count != 1:
            raise ValueError("Retained model assignment contract changed")
    # The new file is a model library; do not retain the old report-writing loop.
    text = text[:text.index("burst_models = {")]
    text += "\n# Reused model functions only; report generation occurs in explicit control scripts.\n"
    # Mapping loader stops at this marker and never executes report code.
    text += "burst_models = {}\n"
    target.write_text(text, encoding="utf-8")
    map_aoi(geometry_source=target, output_path=root/"aoi-mapping.json", secondary_burst_indices=(2,3))


if __name__ == "__main__":
    main()
