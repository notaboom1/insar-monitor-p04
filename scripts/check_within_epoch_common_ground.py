"""Read-only same-ground intra-epoch burst correspondence on retained raw data."""
import json
from pathlib import Path
import numpy as np
import run_same_platform_snap_control as control
from check_pilot_aoi_ground_mapping import inverse
from check_observed_amplitude_correspondence import Burst, PLAN
from insar_monitor.amplitude_diagnostics import normalized_window_search

def main():
    source=control.base/"same_platform_geometry_model_20261011.py"
    code=source.read_text(encoding="utf-8")
    context={"__file__":str(source),"__name__":"within_epoch_model"}
    exec(compile(code[:code.index("burst_models = {")],str(source),"exec"),context)
    parent=control.repo/"work/controlled-third-epoch-20261011-73aad3b91d4348a4b71abd94f32aca54"
    evidence_path=parent/"result.json"
    evidence=json.loads(evidence_path.read_text(encoding="utf-8"))
    plan=json.loads(PLAN.read_text(encoding="utf-8"))
    by_id={p["granule_id"]:p for p in plan["burst_products"]}
    hashes={p["granule"]:p["sha256"] for p in evidence["inputs"] if p["kind"]=="tiff"}
    xml_hashes={p["granule"]:p["sha256"] for p in evidence["inputs"] if p["kind"]=="xml"}
    rows=[];paths=[source,evidence_path,PLAN,Path(__file__)]
    for side,date in (("reference","20210101"),("secondary","20210113")):
        tree_path=parent/"pair"/(side+"-inputs.json")
        tree=json.loads(tree_path.read_text(encoding="utf-8"));paths.append(tree_path)
        ids=sorted(g for g in hashes if date in g)
        if len(ids)!=2:
            raise ValueError("Exactly two retained bursts required")
        bursts=[Burst(by_id[g],tree,hashes[g],xml_hashes[g]) for g in ids]
        parent_xml=context["ref_parent"] if side=="reference" else context["sec_parent_a"]
        models=[context["open_parent_burst"](parent_xml,i) for i in (2,3)]
        for rr in (1400,1425,1450):
            for rc in (11000,11250,11500):
                ground=context["solve_ground"](side,models[0],rr,rc)
                mapped=inverse(context,side,models[1],ground["longitude"],ground["latitude"],ground["ellipsoidal_height_m"])
                if mapped is None:
                    raise ValueError("Ground point outside second retained burst")
                sr,sc=map(round,mapped)
                for hr,hc in ((16,32),(24,48)):
                    template,mask=bursts[0].window(rr,rc,hr,hc)
                    search,search_mask=bursts[1].window(sr,sc,hr+6,hc+6)
                    result=normalized_window_search(template,search,mask,search_mask)
                    reverse=None
                    if "best_ncc" in result:
                        best_r=sr+result["best_residual_rows"];best_c=sc+result["best_residual_columns"]
                        target,target_mask=bursts[1].window(best_r,best_c,hr,hc)
                        reverse_area,reverse_mask=bursts[0].window(rr,rc,hr+6,hc+6)
                        reverse=normalized_window_search(target,reverse_area,target_mask,reverse_mask)
                    rows.append({"epoch":date,"first_burst_local_centre":[rr,rc],"same_ground_second_burst_float":list(mapped),"second_burst_rounded_centre":[sr,sc],"model_ground_longitude_latitude":[ground["longitude"],ground["latitude"]],"window_shape":[2*hr+1,2*hc+1],"search":result,"reverse_search":reverse})
        for burst in bursts:
            paths.extend((burst.path,burst.xml))
    summaries=[]
    for date in ("20210101","20210113"):
        for size in ((33,65),(49,97)):
            selected=[r for r in rows if r["epoch"]==date and tuple(r["window_shape"])==size]
            searched=[r for r in selected if "best_ncc" in r["search"]]
            summaries.append({"epoch":date,"window_shape":list(size),"control_locations":len(selected),"searchable_windows":len(searched),"boundary_peaks":sum(r["search"]["best_at_search_boundary"] for r in searched),"reciprocal_returns_to_original_integer_centre":sum(bool(r["reverse_search"] and r["reverse_search"].get("best_residual_rows")==0 and r["reverse_search"].get("best_residual_columns")==0) for r in searched),"median_predicted_ncc":float(np.median([r["search"]["predicted_centre_ncc"] for r in searched])) if searched else None,"median_best_ncc":float(np.median([r["search"]["best_ncc"] for r in searched])) if searched else None,"maximum_absolute_peak_shift_rows_columns":[max((abs(r["search"][k]) for r in searched),default=None) for k in ("best_residual_rows","best_residual_columns")]})
    report={"status":"WITHIN_EPOCH_COMMON_GROUND_AMPLITUDE_DIAGNOSTIC_NOT_ACCEPTED_CONTINUITY","scientific_readiness":"NOT_VALIDATED","point_scope":"DIAGNOSTIC_OVERLAP_OUTSIDE_REQUESTED_AOI","samples":rows,"summaries":summaries,"evidence_sha256":{str(p):control.file_sha256(p) for p in paths},"limitations":["Ground point from first burst is independently inverted into second burst using that epoch's original EOF; model assumptions share terrain and parent annotation.","Raw cached TIFF and parent XML hashes checked; support supplied by firstValidSample/lastValidSample; zero amplitude remains valid.","Two overlapping window sizes at nine locations per epoch, six-pixel integer search and reciprocal search; not independent sample counts or surveyed truth.","No complex resampling, phase fit, Doppler common-band filter, ESD or acceptance threshold; differing burst looks can reduce observed correlation."]}
    control.atomic_json(control.control/"within-epoch-common-ground-amplitude.json",report)
    print(json.dumps({"status":report["status"],"summaries":summaries}))

if __name__=="__main__":
    main()
