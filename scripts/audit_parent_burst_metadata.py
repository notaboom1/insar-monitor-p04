"""Offline comparison of retained reference parent metadata and diagnostic SAFE."""
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]

def read_xml(path):
    raw = path.read_bytes()
    if len(raw) > 64 * 1024 * 1024 or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Unsafe or oversized XML")
    return ET.fromstring(raw)

def fields(element):
    return {node.tag: (node.text or "").strip() for node in element if len(node) == 0}

def signature(node):
    return (node.tag, (node.text or "").strip(), tuple(sorted(node.attrib.items())), tuple(signature(child) for child in node))

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    prior = json.loads((ROOT / "work/snap-windows-pair-20261009/burst-overlap-phase-20261009.json").read_text(encoding="utf-8"))
    safe_path = next(Path(p) for p in prior["evidence_sha256"] if p.endswith(".xml"))
    if digest(safe_path) != prior["evidence_sha256"][str(safe_path)]:
        raise ValueError("Diagnostic SAFE annotation changed")
    parent_path = next((ROOT / "work/kyiv-pilot-2km-ascending-keepfiles-20261010/reference").glob("*.xml"))
    parent_wrapper = read_xml(parent_path)
    products = [p.find("content") for p in parent_wrapper.findall(".//product")
                if p.findtext("swath") == "IW2" and p.findtext("polarisation") == "VV"]
    if len(products) != 1:
        raise ValueError("Expected one parent IW2/VV annotation")
    parent, safe = products[0], read_xml(safe_path)
    parent_bursts = parent.findall("swathTiming/burstList/burst")
    safe_bursts = safe.findall("swathTiming/burstList/burst")
    comparisons = []
    for index, burst in enumerate(safe_bursts):
        time = burst.findtext("azimuthTime")
        matches = [i for i,b in enumerate(parent_bursts) if b.findtext("azimuthTime") == time]
        if len(matches) != 1:
            raise ValueError("Selected burst time has no unique parent match")
        parent_index = matches[0]
        left, right = fields(parent_bursts[parent_index]), fields(burst)
        changed = [k for k in sorted(set(left)|set(right)) if left.get(k) != right.get(k)]
        comparisons.append(dict(safe_burst_index=index, parent_burst_index=parent_index,
                                azimuth_time=time, changed_leaf_fields=changed,
                                valid_sample_masks_equal=all(left.get(k)==right.get(k) for k in ("firstValidSample","lastValidSample"))))
    scalars = ["swathTiming/linesPerBurst", "swathTiming/samplesPerBurst",
               "imageAnnotation/imageInformation/azimuthTimeInterval",
               "imageAnnotation/imageInformation/slantRangeTime",
               "generalAnnotation/productInformation/rangeSamplingRate",
               "generalAnnotation/productInformation/radarFrequency"]
    scalar_checks = {key:dict(parent=parent.findtext(key),safe=safe.findtext(key),
                             equal=parent.findtext(key)==safe.findtext(key)) for key in scalars}
    record_checks = {}
    for label, path in (("FM", "generalAnnotation/azimuthFmRateList/azimuthFmRate"),
                        ("DC", "dopplerCentroid/dcEstimateList/dcEstimate")):
        left,right=parent.findall(path),safe.findall(path)
        equal = len(left)==len(right) and all(signature(a)==signature(b) for a,b in zip(left,right))
        record_checks[label] = dict(parent_count=len(left),safe_count=len(right),
            lists_equal=equal,per_burst=[dict(safe_burst_index=x["safe_burst_index"],
            parent_burst_index=x["parent_burst_index"],
            parent_index_record_equal=signature(right[x["safe_burst_index"]])==signature(left[x["parent_burst_index"]]),
            crop_index_record_time=right[x["safe_burst_index"]].findtext("azimuthTime"),
            parent_index_record_time=left[x["parent_burst_index"]].findtext("azimuthTime")) for x in comparisons])
    report=dict(status="PARENT_TO_CROPPED_SAFE_METADATA_INDEX_AUDIT",scientific_validation="NOT_VALIDATED",
        parent_burst_count=len(parent_bursts),safe_burst_count=len(safe_bursts),
        bursts=comparisons,scalar_checks=scalar_checks,record_checks=record_checks,
        evidence_sha256={str(p):digest(p) for p in (parent_path,safe_path)},
        limitations=["Retained parent XML is associated with ASF burst acquisition; no new authenticated metadata fetch occurred.",
                     "Matching burst times, valid masks and scalar metadata do not independently prove ground correspondence.",
                     "List-order versus parent-index record differences are diagnostic hypotheses, not a validated phase correction.",
                     "Earlier FM/DC mapping experiments and SNAP formula reproduction remain separate evidence; no processor setting was changed."])
    output=ROOT/"work/parent-burst-metadata-index-audit-20261010-v2.json"
    if output.exists(): raise ValueError("Refusing overwrite")
    output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:report[k] for k in ("parent_burst_count","safe_burst_count","bursts","record_checks","scalar_checks")},indent=2))

if __name__ == "__main__": main()
