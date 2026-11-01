"""Compare two retained native ESD controls without defining science acceptance."""
import json
from pathlib import Path
from xml.etree import ElementTree as ET
import run_same_platform_snap_control as control

def main():
    roots=[control.control/name for name in ("snap-v10-esd-control","snap-v11-esd-average-control")]
    executions=[json.loads((p/"execution.json").read_text(encoding="utf-8")) for p in roots]
    audits=[json.loads((p/"esd-audit.json").read_text(encoding="utf-8")) for p in roots]
    if any(e["status"]!="LOCAL_ESD_CONTROL_COMPLETED_NOT_ACCEPTED_COREGISTRATION" for e in executions):
        raise ValueError("Incomplete native execution")
    if executions[0]["input_sha256"]!=executions[1]["input_sha256"]:
        raise ValueError("Inputs differ")
    for e in executions:
        for path,digest in e["input_sha256"].items():
            if control.file_sha256(Path(path))!=digest:raise ValueError("Input changed")
    parameters=[dict(e["esd_parameters"]) for e in executions]
    estimators=[p.pop("esdEstimator") for p in parameters]
    if estimators!=["Periodogram","Average"] or parameters[0]!=parameters[1]:
        raise ValueError("Control parameters differ beyond estimator")
    graphs=[]
    for root in roots:
        tree=ET.parse(root/"esd-control.xml")
        tree.find("node[@id='ESD']/parameters/esdEstimator").text="CONTROL_ESTIMATOR"
        tree.find("node[@id='Write']/parameters/file").text="CONTROL_OUTPUT"
        graphs.append(ET.tostring(tree.getroot()))
    if graphs[0]!=graphs[1]:raise ValueError("Graph differs beyond estimator/output path")
    for a in audits:
        for path,digest in a["evidence_sha256"].items():
            if control.file_sha256(Path(path))!=digest:raise ValueError("Audit evidence changed")
    support_keys=("reference_centre","common_finite_nonzero_pairs","excluded_pairs","support_mask_sha256")
    support=[[{k:p[k] for k in support_keys} for p in a["samples"]] for a in audits]
    if support[0]!=support[1] or audits[0]["medians"]["before"]!=audits[1]["medians"]["before"]:
        raise ValueError("AOI comparison supports differ")
    result={"status":"NATIVE_ESD_ESTIMATOR_SENSITIVITY_MEASURED_NOT_ACCEPTED",
        "scientific_readiness":"NOT_VALIDATED","estimators":estimators,
        "same_inputs_and_other_parameters":True,"same_aoi_support_masks_and_baseline_metrics":True,
        "estimated_shifts_pixels":{e:a["native_estimated_shifts_pixels"] for e,a in zip(estimators,audits)},
        "average_minus_periodogram_pixels":{axis:audits[1]["native_estimated_shifts_pixels"][axis]-audits[0]["native_estimated_shifts_pixels"][axis] for axis in ("range","azimuth")},
        "aoi_after_medians":{e:a["medians"]["after"] for e,a in zip(estimators,audits)},
        "reference_complex_sample_mismatches":{e:a["reference_complex_sample_mismatches"] for e,a in zip(estimators,audits)},
        "evidence_sha256":{str(p/name):control.file_sha256(p/name) for p in roots for name in ("execution.json","esd-audit.json")},
        "limitations":["Estimator agreement is sensitivity evidence, not independent accuracy or scientific acceptance.","One pair and one burst overlap; retained AOI phase correction reused, not new native interferogram."]}
    control.atomic_json(control.control/"esd-estimator-sensitivity.json",result)
    print(json.dumps(result))

if __name__=="__main__":main()
