"""Candidate duplicate-overlap checks on retained same-platform phase products."""
import json
from pathlib import Path
import numpy as np
import run_same_platform_snap_control as control
from insar_monitor.sample_equality import _envi
from insar_monitor.phase_diagnostics import interferogram_algebra_diagnostics, paired_overlap_phase_diagnostics

def main():
    root=control.control/"snap-v6-overlap-phase"
    execution=json.loads((root/"execution.json").read_text(encoding="utf-8"))
    if execution["status"]!="GEOMETRIC_PHASE_CONTROL_COMPLETED_NOT_PHASE_ACCEPTED":
        raise ValueError("Incomplete retained overlap control")
    mapping_path=control.base/"burst-overlap-phase-20261009.json"
    mapping=json.loads(mapping_path.read_text(encoding="utf-8"))["mapping"]
    r0=np.asarray(mapping["first_burst_local_rows"],dtype=int)-1350
    r1=1508+np.asarray(mapping["second_burst_local_rows"],dtype=int)-1350
    paths=[mapping_path,root/"execution.json",root/"geometric-phase.xml",Path(__file__)]
    def read(folder,name):
        p=root/folder/(name+".img")
        a,h=_envi(p,allow_float32=True)
        if a.shape!=(350,631):
            raise ValueError("Unexpected overlap dimensions")
        paths.extend((p,h))
        return a.astype(float)
    r=read("reramped-aoi.data","i_IW2_VV_mst_01Jan2021")+1j*read("reramped-aoi.data","q_IW2_VV_mst_01Jan2021")
    s=read("reramped-aoi.data","i_IW2_VV_slv1_13Jan2021")+1j*read("reramped-aoi.data","q_IW2_VV_slv1_13Jan2021")
    tag="IW2_VV_01Jan2021_13Jan2021"
    z=read("corrected-ifg-aoi.data","i_ifg_"+tag)+1j*read("corrected-ifg-aoi.data","q_ifg_"+tag)
    flat=read("corrected-ifg-aoi.data","fep_"+tag)
    topo=read("corrected-ifg-aoi.data","topo_"+tag)
    raw=r*np.conj(s)
    common=np.isfinite(r)&np.isfinite(s)&np.isfinite(z)&(r!=0)&(s!=0)&(z!=0)
    support=common[r0,:]&common[r1,:]
    def evaluate(a):
        first,second=a[r0,:],a[r1,:]
        report=paired_overlap_phase_diagnostics(first,second,support)
        aa,bb=first[support],second[support]
        report["normalized_complex_coherence"]=float(abs(np.sum(aa*np.conj(bb)))/np.sqrt(np.sum(abs(aa)**2)*np.sum(abs(bb)**2)))
        report["log_intensity_ncc"]=float(np.corrcoef(np.log1p(abs(aa)**2),np.log1p(abs(bb)**2))[0,1])
        return report
    result={"status":"SAME_PLATFORM_CANDIDATE_DUPLICATE_OVERLAP_DIAGNOSTIC_NOT_ACCEPTED_CONTINUITY","scientific_readiness":"NOT_VALIDATED","point_scope":"DIAGNOSTIC_OVERLAP_OUTSIDE_REQUESTED_AOI","candidate_mapping_rule":mapping["rule"],"candidate_pairs":int(support.size),"finite_nonzero_common_pairs":int(support.sum()),"by_stage":{name:evaluate(a) for name,a in (("raw_reference",r),("resampled_secondary",s),("raw_interferogram",raw),("geometric_corrected_interferogram",z))},"algebra":interferogram_algebra_diagnostics(r,s,z,flat+topo),"evidence_sha256":{str(p):control.file_sha256(p) for p in paths},"limitations":["The retained nearest-time reference overlap mapping supplies candidate pairs; correspondence is not independently accepted.","118 paired rows at 631 same-index columns; reference-local rows and storage index are explicit; no fit, interpolation or phase alignment.","Finite nonzero exported common support only, counted; this does not establish complete annotation support or AOI coverage.","Secondary was geometrically resampled by SNAP; no ESD correction or accepted continuity threshold.","Coherence of duplicate interferograms measures phase-product consistency, not cross-date SAR coherence or deformation accuracy."]}
    control.atomic_json(root/"overlap-phase-audit.json",result)
    print(json.dumps({"status":result["status"],"pairs":result["finite_nonzero_common_pairs"],"by_stage":{k:{"complex_coherence":v["normalized_complex_coherence"],"phase_concentration":v["unit_phasor_concentration"],"amplitude_ncc":v["log_intensity_ncc"]} for k,v in result["by_stage"].items()}}))

if __name__=="__main__":
    main()
