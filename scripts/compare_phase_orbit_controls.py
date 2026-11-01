"""Compare native degree-three/five and original-EOF metadata phase controls."""
import json
from pathlib import Path
import numpy as np
import run_same_platform_snap_control as control
from insar_monitor.sample_equality import _envi
from insar_monitor.phase_diagnostics import interferogram_algebra_diagnostics

def main():
    prior_path=control.control/"snap-v5-geometric-phase/geometric-phase-audit.json"
    model_path=control.control/"orbit-interpolation-timing-audit.json"
    prior=json.loads(prior_path.read_text(encoding="utf-8"))
    model=json.loads(model_path.read_text(encoding="utf-8"))
    paths=[prior_path,model_path,Path(__file__)]
    products={}
    for label,name in (("degree3","snap-v5-geometric-phase"),("degree5","snap-v7-orbit-degree5"),("degree5_original_eof_both_dates","snap-v9-both-original-eof-relative-paths")):
        root=control.control/name
        execution=root/"execution.json"
        report=json.loads(execution.read_text(encoding="utf-8"))
        if report["status"]!="GEOMETRIC_PHASE_CONTROL_COMPLETED_NOT_PHASE_ACCEPTED":
            raise ValueError("Native control incomplete")
        paths.extend((execution,root/"geometric-phase.xml"))
        def read(folder,stem):
            path=root/folder/(stem+".img")
            a,h=_envi(path,allow_float32=True)
            if a.shape!=(210,600):
                raise ValueError("Unexpected retained AOI dimensions")
            paths.extend((path,h))
            return a.astype(float)
        r=read("reramped-aoi.data","i_IW2_VV_mst_01Jan2021")+1j*read("reramped-aoi.data","q_IW2_VV_mst_01Jan2021")
        s=read("reramped-aoi.data","i_IW2_VV_slv1_13Jan2021")+1j*read("reramped-aoi.data","q_IW2_VV_slv1_13Jan2021")
        tag="IW2_VV_01Jan2021_13Jan2021"
        z=read("corrected-ifg-aoi.data","i_ifg_"+tag)+1j*read("corrected-ifg-aoi.data","q_ifg_"+tag)
        phase=read("corrected-ifg-aoi.data","fep_"+tag)+read("corrected-ifg-aoi.data","topo_"+tag)
        products[label]={"reference":r,"secondary":s,"phase":phase,"ifg":z,"algebra":interferogram_algebra_diagnostics(r,s,z,phase)}
    rows=[]
    for i,p in enumerate(prior["samples"]):
        rr,rc=p["reference_centre"];rr-=780;rc-=10950
        mode=model["modes"]
        prediction=mode["adjacent8_dimap_degree5"]["samples"][i]["geometric_phase_rad"]-mode["adjacent8_dimap_cubic"]["samples"][i]["geometric_phase_rad"]
        actual=products["degree5"]["phase"][rr,rc]-products["degree3"]["phase"][rr,rc]
        error_original=p["model_geometric_phase_at_centre_rad"]-products["degree5_original_eof_both_dates"]["phase"][rr,rc]
        patch=np.s_[rr-16:rr+17,rc-32:rc+33]
        coherence={}
        for label,product in products.items():
            a,b,z=product["reference"][patch],product["secondary"][patch],product["ifg"][patch]
            use=np.isfinite(a)&np.isfinite(b)&np.isfinite(z)&(a!=0)&(b!=0)&(z!=0)
            coherence[label]=float(abs(z[use].sum())/np.sqrt(np.sum(abs(a[use])**2)*np.sum(abs(b[use])**2)))
        rows.append({"reference_centre":p["reference_centre"],"predicted_degree5_minus_degree3_phase_rad":float(prediction),"native_degree5_minus_degree3_phase_rad":float(actual),"prediction_minus_native_rad":float(prediction-actual),"original_eof_model_minus_native_both_eof_degree5_unwrapped_rad":float(error_original),"coherence_after_geometric_removal":coherence})
    result={"status":"NATIVE_ORBIT_PHASE_SENSITIVITY_CONFIRMED_NOT_SCIENTIFIC_ACCEPTANCE","scientific_readiness":"NOT_VALIDATED","sample_count":len(rows),"samples":rows,"medians":{k:float(np.median([p[k] for p in rows])) for k in ("predicted_degree5_minus_degree3_phase_rad","native_degree5_minus_degree3_phase_rad","prediction_minus_native_rad","original_eof_model_minus_native_both_eof_degree5_unwrapped_rad")},"degree_only_raster_component_mismatches":{side:int(np.count_nonzero(products["degree3"][side]!=products["degree5"][side])) for side in ("reference","secondary")},"reference_raster_mismatches_after_original_eof_metadata_copy":int(np.count_nonzero(products["degree3"]["reference"]!=products["degree5_original_eof_both_dates"]["reference"])),"algebra_by_control":{k:v["algebra"] for k,v in products.items()},"evidence_sha256":{str(p):control.file_sha256(p) for p in paths},"limitations":["Original radar sources remain unchanged. Changing reference orbit metadata can alter secondary geometric resampling, which is distinct from source sample preservation.","Adjacent orbit cubic approximation and retained reference vector representation explain most initial phase disagreement; a residual model-convention difference can remain.","No empirical phase fit, cycle adjustment, acceptance threshold, ESD or physical displacement.","Nine overlapping interior AOI patches share inputs; independent scientific validation remains open."]}
    result["median_corrected_coherence_by_control"]={label:float(np.median([p["coherence_after_geometric_removal"][label] for p in rows])) for label in products}
    errors=np.asarray([p["original_eof_model_minus_native_both_eof_degree5_unwrapped_rad"] for p in rows])
    result["original_eof_model_residual_rad"]={"median_absolute":float(np.median(abs(errors))),"rms":float(np.sqrt(np.mean(errors**2))),"maximum_absolute":float(np.max(abs(errors)))}
    control.atomic_json(control.control/"native-orbit-phase-controls.json",result)
    print(json.dumps({k:v for k,v in result.items() if k in ("status","medians","degree_only_raster_component_mismatches","reference_raster_mismatches_after_original_eof_metadata_copy","median_corrected_coherence_by_control")}))

if __name__=="__main__":
    main()
