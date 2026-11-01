"""Retained geometric phase and conjugate-product checks; not acceptance."""
import json
from pathlib import Path
import numpy as np
from scipy.constants import c
import run_same_platform_snap_control as control
from check_pilot_aoi_ground_mapping import inverse
from insar_monitor.sample_equality import _envi
from insar_monitor.phase_diagnostics import interferogram_algebra_diagnostics

def main():
    root=control.control/"snap-v5-geometric-phase"
    process=json.loads((root/"execution.json").read_text(encoding="utf-8"))
    if process["status"]!="GEOMETRIC_PHASE_CONTROL_COMPLETED_NOT_PHASE_ACCEPTED":
        raise ValueError("Incomplete geometric phase execution")
    paths=[root/"execution.json",root/"geometric-phase.xml",Path(__file__)]
    def read(folder,name):
        path=root/folder/(name+".img")
        a,h=_envi(path,allow_float32=True)
        if a.shape!=(210,600):
            raise ValueError("Unexpected AOI dimensions")
        paths.extend((path,h))
        return a.astype(np.float64)
    r=read("reramped-aoi.data","i_IW2_VV_mst_01Jan2021")+1j*read("reramped-aoi.data","q_IW2_VV_mst_01Jan2021")
    s=read("reramped-aoi.data","i_IW2_VV_slv1_13Jan2021")+1j*read("reramped-aoi.data","q_IW2_VV_slv1_13Jan2021")
    tag="IW2_VV_01Jan2021_13Jan2021"
    z=read("corrected-ifg-aoi.data","i_ifg_"+tag)+1j*read("corrected-ifg-aoi.data","q_ifg_"+tag)
    flat=read("corrected-ifg-aoi.data","fep_"+tag)
    topo=read("corrected-ifg-aoi.data","topo_"+tag)
    algebra=interferogram_algebra_diagnostics(r,s,z,flat+topo)
    reramp_checks={}
    for suffix,actual in (("mst_01Jan2021",r),("slv1_13Jan2021",s)):
        previous=control.control/"snap-v4/back-geocoded-aoi.data"
        def old(name):
            path=previous/(name+".img")
            array,header=_envi(path,allow_float32=True)
            paths.extend((path,header))
            if array.shape!=actual.shape:
                raise ValueError("Reramp control dimensions differ")
            return array.astype(float)
        deramped=old("i_IW2_VV_"+suffix)+1j*old("q_IW2_VV_"+suffix)
        phase=old("derampDemodPhase_"+suffix)
        expected=deramped*np.exp(-1j*phase)
        valid=np.isfinite(expected)&np.isfinite(actual)&(expected!=0)&(actual!=0)
        error=np.angle(actual[valid]*np.conj(expected[valid]))
        relative=np.abs(np.abs(actual[valid])-np.abs(expected[valid]))/np.abs(actual[valid])
        reramp_checks[suffix]={"formula":"deramped * exp(-i * exported_deramp_phase)","compared_finite_nonzero_samples":int(valid.sum()),"phase_rms_rad":float(np.sqrt(np.mean(error**2))),"phase_p99_absolute_rad":float(np.quantile(abs(error),.99)),"relative_amplitude_error_p99":float(np.quantile(relative,.99))}
    model_path=control.base/"same_platform_geometry_model_20261011.py"
    text=model_path.read_text(encoding="utf-8")
    context={"__file__":str(model_path),"__name__":"geometry_only"}
    exec(compile(text[:text.index("burst_models = {")],str(model_path),"exec"),context)
    master=context["open_parent_burst"](context["ref_parent"],2)
    slave=context["open_parent_burst"](context["sec_parent_a"],2)
    # Radar frequency is read from original parent metadata, never fitted.
    wrapper=context["_xml"](context["ref_parent"],16*1024**2)
    products=[n for n in wrapper.iter() if context["local"](n.tag)=="product" and "iw2-slc-vv" in n.attrib.get("source_filename","").lower()]
    content=context["child"](products[0],"content")
    frequency=float(context["value"](content,"generalAnnotation/productInformation/radarFrequency"))
    wavelength=c/frequency
    mapping_path=control.control/"aoi-mapping.json"
    points=json.loads(mapping_path.read_text(encoding="utf-8"))["samples"]
    rows=[]
    for point in points:
        if point["overlap_side"]!="first_burst":
            raise ValueError("This AOI diagnostic requires first-burst controls")
        rr,rc=point["reference_row"]-780,point["reference_column"]-10950
        region=np.s_[rr-16:rr+17,rc-32:rc+33]
        a,b=r[region],s[region]
        corrected=z[region]
        use=np.isfinite(a)&np.isfinite(b)&np.isfinite(corrected)&(a!=0)&(b!=0)&(corrected!=0)
        denominator=np.sqrt(np.sum(abs(a[use])**2)*np.sum(abs(b[use])**2))
        raw=a[use]*np.conj(b[use])
        flat_only=raw*np.exp(-1j*flat[region][use])
        # One exact model point per patch, no interpolation or fitted surface.
        ground=context["solve_ground"]("reference",master,point["reference_row"],point["reference_column"])
        secondary=inverse(context,"secondary",slave,ground["longitude"],ground["latitude"],ground["ellipsoidal_height_m"])
        if secondary is None:
            raise ValueError("Independent ground mapping outside selected burst")
        secondary_range=slave["range0_m"]+secondary[1]*slave["range_spacing_m"]
        geometric=4*np.pi*(secondary_range-ground["target_slant_range_m"])/wavelength
        exported=float(flat[rr,rc]+topo[rr,rc])
        rows.append({"reference_centre":[point["reference_row"],point["reference_column"]],"finite_nonzero_pairs":int(use.sum()),"excluded_pairs":int(use.size-use.sum()),"coherence_reramped_without_geometric_removal":float(abs(raw.sum())/denominator),"coherence_flat_only":float(abs(flat_only.sum())/denominator),"coherence_flat_plus_topographic":float(abs(corrected[use].sum())/denominator),"model_geometric_phase_at_centre_rad":float(geometric),"snap_geometric_phase_at_centre_rad":exported,"model_minus_snap_phase_unwrapped_rad":float(geometric-exported),"model_minus_snap_phase_wrapped_rad":float(np.angle(np.exp(1j*(geometric-exported)))),"model_range_difference_m":float(secondary_range-ground["target_slant_range_m"]),"ground_solver_range_residual_m":ground["range_residual_m"]})
    paths.extend((model_path,mapping_path,Path(context["ORBIT_PATHS"]["reference"]),Path(context["ORBIT_PATHS"]["secondary"]),context["ref_parent"],context["sec_parent_a"],context["dem_zip"],context["egm_zip"]))
    result={"status":"GEOMETRIC_PHASE_ALGEBRA_AND_MODEL_CENTRE_DIAGNOSTIC_NOT_ACCEPTANCE","scientific_readiness":"NOT_VALIDATED","sample_count":len(rows),"radar_frequency_hz":frequency,"wavelength_m":wavelength,"algebra":algebra,"samples":rows,"medians":{k:float(np.median([p[k] for p in rows])) for k in ("coherence_reramped_without_geometric_removal","coherence_flat_only","coherence_flat_plus_topographic","model_minus_snap_phase_unwrapped_rad")},"evidence_sha256":{str(p):control.file_sha256(p) for p in paths},"limitations":["Independent numerical solver shares parent annotations, precise EOF and terrain; this is model consistency, not surveyed truth.","Direct model uses eight-node Lagrange EOF interpolation; SNAP uses orbitDegree=3 and fitted flat-earth polynomial. Differences are not displacement.","Geometric phase is 4*pi*(Rsecondary-Rreference)/wavelength. No empirical phase fit or modulo-cycle adjustment was applied.","Nine overlapping first-burst AOI patches only; cross-burst continuity and ESD remain untested here.","Algebra agreement is bounded by float32 exported phase rounding and does not validate geometry or physical motion."]}
    result["reramp_checks"]=reramp_checks
    control.atomic_json(root/"geometric-phase-audit.json",result)
    print(json.dumps({"status":result["status"],"medians":result["medians"],"phase_algebra":algebra["circular_phase_error_rad"]}))

if __name__=="__main__":
    main()
