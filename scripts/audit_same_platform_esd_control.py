"""Preserve native ESD estimates and compare common-support AOI patches."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import run_same_platform_snap_control as control
from insar_monitor.sample_equality import _envi

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--estimator",choices=("Periodogram","Average"),default="Periodogram")
    estimator=parser.parse_args().estimator
    root=control.control/("snap-v10-esd-control" if estimator=="Periodogram" else "snap-v11-esd-average-control")
    execution_path=root/"execution.json"
    execution=json.loads(execution_path.read_text(encoding="utf-8"))
    if execution["status"]!="LOCAL_ESD_CONTROL_COMPLETED_NOT_ACCEPTED_COREGISTRATION":
        raise ValueError("Incomplete native ESD")
    if execution["esd_parameters"]["esdEstimator"]!=estimator:
        raise ValueError("Unexpected native estimator")
    paths=[execution_path,root/"esd-control.xml",root/"esd-control.log",root/"esd-aoi.dim",Path(__file__)]
    estimates={}
    pair="IW2_VV_mst_01Jan2021_IW2_VV_slv1_13Jan2021"
    for axis in ("range","azimuth"):
        source=Path.home()/".snap/var/log"/("IW2_"+axis+"_shifts.json")
        if source.stat().st_size>1024**2:
            raise ValueError("Native shift report exceeds bound")
        retained=root/source.name
        if retained.exists():
            raw=retained.read_bytes()
        else:
            raw=source.read_bytes()
            # Bind the first capture to this execution, not an older SNAP run.
            age=execution_path.stat().st_mtime-source.stat().st_mtime
            if not -5<=age<=execution["execution"]["elapsed_seconds"]+10:
                raise ValueError("Native shift report outside execution interval")
            with retained.open("xb") as output:output.write(raw)
        report=json.loads(raw.decode("utf-8"))
        if set(report)!={pair} or not np.isfinite(report[pair]):
            raise ValueError("Native shift report does not match selected pair")
        estimates[axis]=float(report[pair]);paths.append(retained)
    prior=control.control/"snap-v9-both-original-eof-relative-paths"
    def read(folder,name):
        p=folder/(name+".img");a,h=_envi(p,allow_float32=True)
        if a.shape!=(210,600):raise ValueError("Unexpected local crop dimensions")
        paths.extend((p,h));return a.astype(float)
    products={}
    for stage,folder in (("before",prior/"reramped-aoi.data"),("after",root/"esd-aoi.data")):
        products[stage]=(read(folder,"i_IW2_VV_mst_01Jan2021")+1j*read(folder,"q_IW2_VV_mst_01Jan2021"),read(folder,"i_IW2_VV_slv1_13Jan2021")+1j*read(folder,"q_IW2_VV_slv1_13Jan2021"))
    tag="IW2_VV_01Jan2021_13Jan2021"
    phase=sum(read(prior/"corrected-ifg-aoi.data",name+"_"+tag) for name in ("fep","topo"))
    mapping_path=control.control/"aoi-mapping.json"
    points=json.loads(mapping_path.read_text(encoding="utf-8"))["samples"];paths.append(mapping_path)
    rows=[]
    for p in points:
        rr,rc=p["reference_row"]-780,p["reference_column"]-10950
        region=np.s_[rr-16:rr+17,rc-32:rc+33]
        use=np.ones((33,65),bool)
        for r,s in products.values():
            use&=np.isfinite(r[region])&np.isfinite(s[region])&(r[region]!=0)&(s[region]!=0)
        metrics={}
        for stage,(r,s) in products.items():
            a,b=r[region][use],s[region][use]
            z=a*np.conj(b)*np.exp(-1j*phase[region][use])
            metrics[stage]={"log_intensity_ncc":float(np.corrcoef(np.log1p(abs(a)**2),np.log1p(abs(b)**2))[0,1]),"complex_coherence_with_reused_reference_geometric_phase":float(abs(z.sum())/np.sqrt(np.sum(abs(a)**2)*np.sum(abs(b)**2)))}
        rows.append({"reference_centre":[p["reference_row"],p["reference_column"]],"common_finite_nonzero_pairs":int(use.sum()),"excluded_pairs":int(use.size-use.sum()),"support_mask_sha256":hashlib.sha256(use.tobytes()).hexdigest(),"metrics":metrics})
    result={"status":"LOCAL_ESD_ESTIMATES_AND_AOI_DIAGNOSTICS_NOT_ACCEPTED_COREGISTRATION","scientific_readiness":"NOT_VALIDATED","native_estimated_shifts_pixels":estimates,"native_parameters":execution["esd_parameters"],"reference_complex_sample_mismatches":int(np.count_nonzero(products["before"][0]!=products["after"][0])),"samples":rows,"medians":{stage:{key:float(np.median([p["metrics"][stage][key] for p in rows])) for key in rows[0]["metrics"][stage]} for stage in products},"evidence_sha256":{str(p):control.file_sha256(p) for p in paths},"limitations":["Native thresholds are internal SNAP estimator settings, not independent acceptance criteria.","One selected two-burst pair, one overlap; shift estimates are not physical ground displacement.","AOI patch phase uses the retained pre-ESD geometric correction on the unchanged reference grid, without a new native Interferogram export.","Common finite nonzero support used for both before/after comparisons; no fitted phase or threshold.","The nine AOI patches are outside the overlap used for azimuth ESD, but independence from native range-correlation training windows is not established."]}
    control.atomic_json(root/"esd-audit.json",result)
    print(json.dumps({k:result[k] for k in ("status","native_estimated_shifts_pixels","reference_complex_sample_mismatches","medians")}))

if __name__=="__main__":main()
