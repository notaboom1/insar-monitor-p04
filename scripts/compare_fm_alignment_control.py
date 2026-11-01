"""Compare isolated SNAP FM-alignment control with preserved baseline crop."""
from pathlib import Path
import json, hashlib
import xml.etree.ElementTree as ET
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"work/snap-windows-pair-20261009"
OUT=ROOT/"work/fm-aligned-control-20261010"

def signature(node):
    return (node.tag,tuple(sorted(node.attrib.items())),(node.text or "").strip(),tuple(signature(c) for c in node))

def read_band(directory,name):
    header=directory/(name+".hdr")
    entries={line.split("=",1)[0].strip():line.split("=",1)[1].strip() for line in header.read_text().splitlines() if "=" in line}
    if [int(entries[k]) for k in ("lines","samples","bands","data type","header offset")] != [350,631,1,4,0]:
        raise ValueError("Unexpected ENVI layout")
    if entries["interleave"].lower() != "bsq": raise ValueError("Unexpected interleave")
    dtype={"0":"<f4","1":">f4"}[entries["byte order"]]
    image=header.with_suffix(".img")
    if image.stat().st_size != 350*631*4: raise ValueError("Truncated raster")
    return np.frombuffer(image.read_bytes(),dtype=dtype).reshape(350,631)

def main():
    execution=json.loads((OUT/"execution-v3.json").read_text())
    if execution["exit_code"] != 0: raise ValueError("SNAP failed")
    original=ET.parse(BASE/"reference-orbit.dim").getroot()
    modified=ET.parse(OUT/"reference-fm-aligned-v3.dim").getroot()
    for root in (original,modified):
        parents={c:p for p in root.iter() for c in p}
        for node in list(root.iter("MDElem")):
            if node.get("name")=="azimuthFmRateList": parents[node].remove(node)
        for node in root.iter():
            if node.tag not in ("DATA_FILE_PATH", "TIE_POINT_GRID_FILE_PATH"): continue
            path=Path(node.get("href"))
            if not path.is_absolute():
                if path.parts[0]=="reference-fm-aligned-v3.data": path=Path("reference-orbit.data").joinpath(*path.parts[1:])
                path=(BASE/path).resolve()
            node.set("href",str(path))
    if signature(original)!=signature(modified): raise ValueError("Other reference metadata changed")
    mapping=json.loads((BASE/"burst-overlap-phase-20261009.json").read_text())["mapping"]
    r0=np.asarray(mapping["first_burst_local_rows"])-1350
    r1=1508+np.asarray(mapping["second_burst_local_rows"])-1350
    baseline=BASE/"back-geocoded-deramp-phase-crop-reramp-disabled-20261010.data"
    control=OUT/"control-v3.data"
    pairs={}; phases={}; arrays=[]
    for label,directory in (("baseline",baseline),("fm_aligned",control)):
        i=read_band(directory,"i_IW2_VV_mst_01Jan2021")
        q=read_band(directory,"q_IW2_VV_mst_01Jan2021")
        z=np.asarray(i)+1j*np.asarray(q)
        pairs[label]=(z[r0,:],z[r1,:])
        phases[label]=np.asarray(read_band(directory,"derampDemodPhase_mst_01Jan2021"))
        arrays.append(z)
    valid=np.ones(pairs["baseline"][0].shape,dtype=bool)
    for pair in pairs.values():
        for z in pair: valid &= np.isfinite(z)&(np.abs(z)>0)
    metrics={}
    for label,(a,b) in pairs.items():
        residual=b[valid]*np.conj(a[valid])
        unit=residual/np.abs(residual)
        metrics[label]=dict(samples=int(valid.sum()),normalized_complex_coherence=float(abs(residual.sum())/np.abs(residual).sum()),
                           unit_phasor_concentration=float(abs(unit.mean())),mean_phase_rad=float(np.angle(unit.mean())))
    delta=np.angle(np.exp(1j*(phases["fm_aligned"]-phases["baseline"])))
    differences=dict(phase_median_abs_wrapped_change_rad=float(np.median(np.abs(delta))),
                     phase_p99_abs_wrapped_change_rad=float(np.quantile(np.abs(delta),.99)),
                     relative_master_amplitude_l2_change=float(np.sqrt(np.sum((np.abs(arrays[1])-np.abs(arrays[0]))**2,dtype=np.float64)/np.sum(np.abs(arrays[0])**2,dtype=np.float64))))
    paths=[OUT/"control-v3.xml",OUT/"reference-fm-aligned-v3.dim",OUT/"execution-v3.json",OUT/"preparation-v3.json",BASE/"reference-orbit.dim"]
    for directory in (baseline,control):
        for name in ("i_IW2_VV_mst_01Jan2021","q_IW2_VV_mst_01Jan2021","derampDemodPhase_mst_01Jan2021"):
            paths.extend([directory/(name+".hdr"),directory/(name+".img")])
    report=dict(status="FM_ALIGNMENT_CONTROL_COMPLETED_NOT_SCIENTIFIC_VALIDATION",scientific_validation="NOT_VALIDATED",
        crop=[10939,1350,631,350],execution=execution,only_reference_fm_metadata_changed=True,
        common_finite_nonzero_pairs=int(valid.sum()),overlap_metrics=metrics,output_differences=differences,
        evidence_sha256={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        limitations=["Reference same-acquisition duplicate overlap only; no cross-epoch phase or absolute geometry validation.",
                     "Common finite nonzero output support is diagnostic, not an independent calibrated secondary valid mask.",
                     "No physical acceptance threshold; original products and settings are preserved."])
    output=OUT/"comparison.json"
    if output.exists(): raise ValueError("Refusing overwrite")
    output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"metrics":metrics,"differences":differences},indent=2))

if __name__=="__main__": main()
