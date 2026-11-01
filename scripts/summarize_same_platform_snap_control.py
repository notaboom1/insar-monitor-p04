"""Measure retained deramped AOI patches without inventing phase acceptance."""
import json
import re
from pathlib import Path
import numpy as np
import run_same_platform_snap_control as control

def read(directory, name):
    hdr = (directory / (name+".hdr")).read_text()
    values = {key: int(re.search(r"(?m)^"+key+r"\s*=\s*(\d+)",hdr).group(1)) for key in ("samples","lines","data type","byte order","header offset")}
    if values["data type"] != 4 or values["header offset"] != 0:
        raise ValueError("Expected explicit float32 export")
    shape = (values["lines"], values["samples"])
    path = directory / (name+".img")
    if path.stat().st_size != np.prod(shape)*4 or np.prod(shape)>1_000_000:
        raise ValueError("Unexpected raster size")
    return np.memmap(path, mode="r",dtype=(">" if values["byte order"] else "<")+"f4",shape=shape)

def main():
    root = control.control / "snap-v4"
    execution = json.loads((root/"execution.json").read_text())
    if execution["status"] != "BACK_GEOCODING_COMPLETED_NOT_PHASE_ACCEPTED":
        raise ValueError("Incomplete local diagnostic")
    directory = root / "back-geocoded-aoi.data"
    r = read(directory,"i_IW2_VV_mst_01Jan2021").astype(float)+1j*read(directory,"q_IW2_VV_mst_01Jan2021")
    s = read(directory,"i_IW2_VV_slv1_13Jan2021").astype(float)+1j*read(directory,"q_IW2_VV_slv1_13Jan2021")
    offsets = {key:read(directory,name+"_slv1_13Jan2021") for key,name in (("rows","azOffset"),("columns","rgOffset"))}
    points = json.loads((control.control/"aoi-mapping.json").read_text())["samples"]
    rows = []
    for p in points:
        rr,rc = p["reference_row"]-780,p["reference_column"]-10950
        patch = np.s_[rr-16:rr+17,rc-32:rc+33]
        if not 16<=rr<r.shape[0]-16 or not 32<=rc<r.shape[1]-32:
            raise ValueError("AOI window outside retained crop")
        a,b=r[patch],s[patch]
        use=np.isfinite(a)&np.isfinite(b)&(a!=0)&(b!=0)
        if not use.any():
            raise ValueError("Empty exported complex support")
        a,b=a[use],b[use]
        cross=a*np.conj(b)
        coherence=float(abs(cross.sum())/np.sqrt(np.sum(abs(a)**2)*np.sum(abs(b)**2)))
        amp_a,amp_b=np.log1p(abs(a)**2),np.log1p(abs(b)**2)
        row={"reference_centre":[p["reference_row"],p["reference_column"]],"window_shape":[33,65],"finite_nonzero_pairs":int(use.sum()),"excluded_pairs":int(use.size-use.sum()),"normalized_complex_coherence_no_flat_earth_removal":coherence,"log_intensity_ncc":float(np.corrcoef(amp_a,amp_b)[0,1]),"unit_phasor_concentration":float(abs(np.mean(cross/abs(cross)))),"snap_offset_at_centre":{k:float(v[rr,rc]) for k,v in offsets.items()}}
        rows.append(row)
    paths=[root/"execution.json",root/"back-geocoded-aoi.dim",control.control/"aoi-mapping.json",Path(__file__)] + list(directory.glob("*.hdr"))+list(directory.glob("*.img"))
    result={"status":"SAME_PLATFORM_DERAMPED_AOI_PATCH_DIAGNOSTICS_NOT_PHASE_ACCEPTED","scientific_readiness":"NOT_VALIDATED","sample_count":len(rows),"samples":rows,"median_complex_coherence_no_flat_earth_removal":float(np.median([p["normalized_complex_coherence_no_flat_earth_removal"] for p in rows])),"median_log_intensity_ncc":float(np.median([p["log_intensity_ncc"] for p in rows])),"evidence_sha256":{str(p):control.file_sha256(p) for p in paths},"limitations":["Both complex products are SNAP deramped with reramp disabled; secondary resampled with BISINC_5_POINT_INTERPOLATION.","No flat-earth/topographic phase removal, phase fitting, ESD, displacement or acceptance threshold.","Nine overlapping AOI interior patches are not independent validation or full spatial coverage.","Exported finite nonzero pairs only; excluded zero pairs are counted without assuming zero phase.","Source EOF vectors copied into diagnostic metadata; this is not production Apply-Orbit-File or P1.2."]}
    control.atomic_json(root/"aoi-patch-diagnostics.json",result)
    print(json.dumps({k:v for k,v in result.items() if k not in ("samples","evidence_sha256","limitations")}))

if __name__ == "__main__":
    main()
