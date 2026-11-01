"""Verify direct native block evidence against retained raster-control estimates."""
import json
from pathlib import Path
import run_same_platform_snap_control as control
control.control=control.repo/"work"
from insar_monitor.esd_block_diagnostics import summarize_esd_blocks
from insar_monitor.snap_diagnostics import inspect_snap_esd


def main():
    root=control.control/"cd14a"
    execution=json.loads((root/"execution.json").read_text(encoding="utf-8"))
    if execution["status"]!="DIRECT_NATIVE_BLOCK_DIAGNOSTIC_COMPLETED_NOT_ACCEPTED":
        raise ValueError("Incomplete direct native control")
    path=root/"direct-block-diagnostics.json"
    if control.file_sha256(path)!=execution["diagnostic_sha256"]:
        raise ValueError("Direct native report changed")
    report=json.loads(path.read_text(encoding="utf-8"))
    for name,digest in report["evidence_sha256"].items():
        if control.file_sha256(Path(name))!=digest:raise ValueError("Captured block evidence changed")
    for name,digest in report["native_module_sha256"].items():
        if control.file_sha256(Path(name))!=digest:raise ValueError("Installed native module changed")
    for name,digest in execution["input_sha256"].items():
        if control.file_sha256(Path(name))!=digest:raise ValueError("Retained input changed")
    if control.file_sha256(root/"executed-script.py")!=execution["script_sha256"]:
        raise ValueError("Executed script snapshot mismatch")
    source_graph=control.control/"ce14/esd.xml"
    if control.file_sha256(source_graph)!=execution["source_graph_sha256"]:
        raise ValueError("Executed source graph changed")
    rows={};paths=[root/"execution.json",path,source_graph,Path(__file__),control.repo/"src/insar_monitor/esd_block_diagnostics.py"]
    identity="IW1_VV_mst_10Aug2019_IW1_VV_slv1_22Aug2019"
    for estimator,prior in (("Periodogram","ce14"),("Average","ce14")):
        method=report["methods"][estimator]
        imported=inspect_snap_esd(root/estimator/"native-metadata.dim")
        if len(imported["pairs"])!=1 or imported["pairs"][0]["identity"]!=identity:
            raise ValueError("Unexpected pair or source roles")
        blocks=imported["pairs"][0]["sections"]["Azimuth_Shift_Per_Block"]["IW1"]
        if blocks!=method["blocks"] or summarize_esd_blocks(blocks)!=method["summary"]:
            raise ValueError("Block metadata or numerical summary mismatch")
        original=control.control/prior
        paths.extend((original/"execution.json",original/"IW1_azimuth_shifts.json"))
        baseline=json.loads((original/"execution.json").read_text(encoding="utf-8"))
        if baseline["input_sha256"]!=execution["input_sha256"]:raise ValueError("Source inputs differ")
        a,b=dict(method["native_parameters"]),dict(baseline["esd_parameters"])
        if a.pop("doNotWriteTargetBands")!="true" or b.pop("doNotWriteTargetBands")!="false" or a!={**b,"esdEstimator":estimator}:
            raise ValueError("Other native parameters differ")
        expected=json.loads((original/"IW1_azimuth_shifts.json").read_text(encoding="utf-8"))[identity]
        summary=method["summary"]
        native_range=summary["leave_one_block_out_mean_range_pixels"]
        rows[estimator]={"native_minus_retained_raster_control_pixels":method["native_json_shift_pixels"]-expected if estimator=="Periodogram" else None,
            "positive_weight_blocks":summary["positive_weight_blocks"],"zero_weight_blocks":summary["zero_weight_blocks"],
            "native_overall_shift_pixels":method["native_json_shift_pixels"],
            "raw_block_shift_range_pixels":summary.get("positive_weight_shift_range_pixels"),
            "weighted_block_rms_spread_pixels":summary["weighted_block_rms_spread_pixels"],
            "weight_concentration_equivalent_blocks":summary["weight_concentration_equivalent_blocks"],
            "leave_one_block_out_correction_range_pixels":None if native_range is None else [-native_range[1],-native_range[0]],
            "overall_plus_weighted_block_mean_pixels":method["overall_plus_weighted_block_mean_pixels"]}
    result={"status":"DIRECT_NATIVE_ESD_BLOCK_PROVENANCE_AND_SENSITIVITY_VERIFIED_NOT_ACCEPTED",
        "scientific_readiness":"NOT_VALIDATED","methods":rows,"average_has_retained_raster_baseline":False,
        "evidence_sha256":{str(p):control.file_sha256(p) for p in paths},
        "limitations":["Deletion range is block influence in one overlap, not a confidence interval or independently measured ESD error.",
            "Reference/secondary roles and native inputs/settings checked; two methods are not independent scientific truth.",
            "Metadata float32 rounding contributes to aggregation reconstruction residuals."]}
    control.atomic_json(root/"block-audit.json",result)
    print(json.dumps(result))


if __name__=="__main__":main()
