"""Isolate retained orbit interpolation and annotation timing sensitivity."""
import json
from datetime import datetime, timezone
from pathlib import Path
from defusedxml import ElementTree as ET
import numpy as np
import run_same_platform_snap_control as control
from check_pilot_aoi_ground_mapping import inverse

def dimap_orbit(path):
    root=ET.parse(path).getroot()
    vectors=root.find("Dataset_Sources/MDElem[@name='metadata']/MDElem[@name='Abstracted_Metadata']/MDElem[@name='Orbit_State_Vectors']")
    months=dict(zip("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(),range(1,13)))
    dates=[]; states=[]
    for vector in vectors:
        fields={n.get("name"):n.text for n in vector.findall("MDATTR")}
        day,month,rest=fields["time"].split("-",2)
        stamp=datetime.fromisoformat(f"{rest[:4]}-{months[month]:02d}-{int(day):02d}T{rest[5:]}").replace(tzinfo=timezone.utc)
        dates.append(stamp)
        states.append([float(fields[k]) for k in ("x_pos","y_pos","z_pos","x_vel","y_vel","z_vel")])
    times=np.asarray([(p-dates[0]).total_seconds() for p in dates]); states=np.asarray(states)
    if len(times)<8 or not np.all(np.diff(times)>0) or not np.all(np.isfinite(states)):
        raise ValueError("Invalid retained DIMAP orbit")
    return times,states,path.name,dates[0]

def main():
    source=control.base/"same_platform_geometry_model_20261011.py"
    code=source.read_text(encoding="utf-8")
    context={"__file__":str(source),"__name__":"interpolation_control"}
    exec(compile(code[:code.index("burst_models = {")],str(source),"exec"),context)
    original_get=context["get_orbit"]; original_lagrange=context["lagrange"]
    native_paths={"reference":control.base/"reference-orbit.dim","secondary":control.control/"snap-v3/secondary-eof.dim"}
    native={side:dimap_orbit(path) for side,path in native_paths.items()}
    fits={}
    for side,(times,states,_,epoch) in native.items():
        origin=times[len(times)//2]
        coefficients=np.polynomial.polynomial.polyfit((times-origin)/10,states[:,:3],3)
        fits[id(times)]=(origin,coefficients)
    def polynomial(times,states,t):
        if not times[0]<=t<=times[-1]:
            raise ValueError("Polynomial orbit would extrapolate")
        origin,coefficients=fits[id(times)]
        x=(t-origin)/10
        position=np.asarray([np.polynomial.polynomial.polyval(x,coefficients[:,i]) for i in range(3)])
        velocity=np.asarray([np.polynomial.polynomial.polyval(x,np.polynomial.polynomial.polyder(coefficients[:,i]))/10 for i in range(3)])
        return np.concatenate((position,velocity))
    master=context["open_parent_burst"](context["ref_parent"],2)
    slave=context["open_parent_burst"](context["sec_parent_a"],2)
    centre=context["solve_ground"]("reference",master,master["lines_per_burst"]//2,12910)
    xyz=np.asarray(context["transform"].transform(centre["longitude"],centre["latitude"],centre["ellipsoidal_height_m"]))
    adjacent={}; selections={}
    for side,(times,states,label,epoch) in native.items():
        nearest=int(np.argmin(np.linalg.norm(states[:,:3]-xyz,axis=1)))
        start=max(0,min(nearest-3,len(times)-8)); stop=start+8
        selected_times=times[start:stop].copy();selected_states=states[start:stop].copy()
        origin=selected_times[len(selected_times)//2]
        coefficients=np.polynomial.polynomial.polyfit((selected_times-origin)/10,selected_states[:,:3],3)
        fits[id(selected_times)]=(origin,coefficients)
        adjacent[side]=(selected_times,selected_states,label,epoch)
        selections[side]={"nearest_vector_index_zero_based":nearest,"selected_half_open_indices":[start,stop],"selected_span_seconds":float(selected_times[-1]-selected_times[0])}
    audit_path=control.control/"snap-v5-geometric-phase/geometric-phase-audit.json"
    previous=json.loads(audit_path.read_text(encoding="utf-8"))
    modes={}
    for name in ("original_eof_lagrange8","retained_dimap_lagrange8","retained_dimap_cubic","retained_dimap_cubic_zero_annotation_time_correction","adjacent8_dimap_cubic","adjacent8_dimap_cubic_zero_annotation_time_correction","adjacent8_dimap_degree5"):
        if name=="adjacent8_dimap_degree5":
            for side,(times,states,label,epoch) in adjacent.items():
                origin=times[len(times)//2]
                fits[id(times)]=(origin,np.polynomial.polynomial.polyfit((times-origin)/10,states[:,:3],5))
        selected=adjacent if name.startswith("adjacent8") else native
        context["get_orbit"]=original_get if name=="original_eof_lagrange8" else lambda side:selected[side]
        context["lagrange"]=polynomial if "cubic" in name or "degree5" in name else original_lagrange
        mm,ss=dict(master),dict(slave)
        if "zero_annotation" in name:
            mm["time_corrections"]=np.zeros_like(mm["time_corrections"])
            ss["time_corrections"]=np.zeros_like(ss["time_corrections"])
        rows=[]
        for point in previous["samples"]:
            row,column=point["reference_centre"]
            ground=context["solve_ground"]("reference",mm,row,column)
            secondary=inverse(context,"secondary",ss,ground["longitude"],ground["latitude"],ground["ellipsoidal_height_m"])
            if secondary is None:
                raise ValueError("Sensitivity point outside retained burst")
            difference=ss["range0_m"]+secondary[1]*ss["range_spacing_m"]-ground["target_slant_range_m"]
            phase=4*np.pi*difference/previous["wavelength_m"]
            rows.append({"reference_centre":[row,column],"geometric_phase_rad":float(phase),"model_minus_snap_unwrapped_rad":float(phase-point["snap_geometric_phase_at_centre_rad"]),"reference_time_correction_s":ground["range_dependent_start_time_correction_s"],"ground_range_residual_m":ground["range_residual_m"]})
        errors=[p["model_minus_snap_unwrapped_rad"] for p in rows]
        modes[name]={"samples":rows,"median_model_minus_snap_unwrapped_rad":float(np.median(errors)),"max_absolute_model_minus_snap_unwrapped_rad":float(np.max(np.abs(errors)))}
    paths=[source,audit_path,Path(__file__),*native_paths.values(),Path(context["ORBIT_PATHS"]["reference"]),Path(context["ORBIT_PATHS"]["secondary"]),context["ref_parent"],context["sec_parent_a"],context["dem_zip"],context["egm_zip"]]
    report={"status":"ORBIT_INTERPOLATION_TIMING_SENSITIVITY_NOT_SCIENTIFIC_ACCEPTANCE","scientific_readiness":"NOT_VALIDATED","retained_vector_counts":{s:len(v[0]) for s,v in native.items()},"modes":modes,"evidence_sha256":{str(p):control.file_sha256(p) for p in paths},"limitations":["Cubic fit reproduces the documented normalized least-squares position-polynomial model; numerical equivalence to installed Java is not yet independently verified.","Cubic velocity is the derivative of position, not separately interpolated supplied velocity.","Only interpolation and annotation timing conventions change; no fitted phase, cycle correction or radar data edits.","Nine interior model points sharing EOF/terrain inputs, not surveyed controls; no displacement inferred."]}
    output=control.control/"orbit-interpolation-timing-audit.json"
    report["adjacent_vector_selection"]=selections
    control.atomic_json(output,report)
    print(json.dumps({"status":report["status"],"vector_counts":report["retained_vector_counts"],"mode_medians":{n:r["median_model_minus_snap_unwrapped_rad"] for n,r in modes.items()}}))

if __name__=="__main__":
    main()
