"""Compare duplicate-overlap cross-epoch IFG before/after reference FM alignment."""
from pathlib import Path
import json,hashlib
import numpy as np
ROOT=Path(__file__).resolve().parents[1]; BASE=ROOT/"work/snap-windows-pair-20261009"; OUT=ROOT/"work/fm-aligned-control-20261010"
def band(directory,stem):
 h=(directory/(stem+".hdr")).read_text(encoding="utf-8")
 fields={line.split("=",1)[0].strip():line.split("=",1)[1].strip() for line in h.splitlines() if "=" in line}
 if (int(fields["lines"]),int(fields["samples"]),int(fields["bands"]),int(fields["data type"]),int(fields["byte order"])) != (350,631,1,4,1): raise ValueError("Unexpected raster format")
 image=(directory/(stem+".img")).read_bytes()
 if len(image)!=350*631*4: raise ValueError("Incomplete crop raster")
 return np.frombuffer(image,dtype=">f4").reshape(350,631).astype(np.float64)
def metrics(first,second,mask):
 a,b=first[mask],second[mask]
 cross=b*np.conj(a);unit=cross/np.abs(cross)
 phase=np.angle(unit)
 return dict(pairs=int(mask.sum()),normalized_complex_coherence=float(abs(cross.sum())/np.sum(np.abs(cross))),
     phase_unit_phasor_concentration=float(abs(unit.mean())),phase_mean_rad=float(np.angle(unit.mean())),
     phase_rms_about_zero_rad=float(np.sqrt(np.mean(phase**2))),phase_p99_abs_rad=float(np.quantile(np.abs(phase),.99)))
def main():
 prior=json.loads((BASE/"burst-overlap-phase-20261009.json").read_text())
 mapping=prior["mapping"];cols0,cols1=mapping["column_interval_half_open"]
 r0=np.asarray(mapping["first_burst_local_rows"],dtype=int);r1=np.asarray(mapping["second_burst_local_rows"],dtype=int)
 assert len(r0)==len(r1)
 windows=(("baseline",BASE/"back-geocoded-deramp-phase-crop-reramp-disabled-20261010.data"),
          ("fm_aligned",OUT/"control-v3.data"))
 ifg={};support=None;inputs=[]
 for label,d in windows:
  bands={key+"_"+pol:band(d,f"{key}_IW2_VV_{pol}_"+("01Jan2021" if pol=="mst" else "07Jan2021")) for key in ("i","q") for pol in ("mst","slv1")}
  z={pol:bands['i_'+pol]+1j*bands['q_'+pol] for pol in ('mst','slv1')}
  pairs=[]
  for rows in (r0,1508+r1):
   rr=rows-1350;cc=np.arange(cols0,cols1)-10939
   master=z['mst'][np.ix_(rr,cc)];slave=z['slv1'][np.ix_(rr,cc)]
   pairs.append(master*np.conj(slave))
  ifg[label]=pairs
  valid=np.ones(pairs[0].shape,dtype=bool)
  for item in pairs:valid &= np.isfinite(item)&(np.abs(item)>0)
  support=valid if support is None else support&valid
  inputs.extend(d/(f"{key}_IW2_VV_{pol}_{'01Jan2021' if pol=='mst' else '07Jan2021'}.{ext}") for key in ("i","q") for pol in ('mst','slv1') for ext in ('hdr','img'))
 results={label:metrics(*pairs,support) for label,pairs in ifg.items()}
 phase_change=np.angle(np.exp(1j*(np.angle(ifg['fm_aligned'][0])-np.angle(ifg['baseline'][0]))))
 second_change=np.angle(np.exp(1j*(np.angle(ifg['fm_aligned'][1])-np.angle(ifg['baseline'][1]))))
 report=dict(status="CROSS_EPOCH_DUPLICATE_OVERLAP_FM_CONTROL_DIAGNOSTIC",scientific_validation="NOT_VALIDATED",
  convention="master multiplied by conjugate(slave); compare second burst IFG phase against first on nearest-time paired reference rows",
  crop=[10939,1350,631,350],shared_finite_nonzero_pairs=int(support.sum()),metrics=results,
  change_in_cross_epoch_ifg=dict(first_burst_phase_median_abs_rad=float(np.median(np.abs(phase_change[support]))),
       first_burst_phase_p99_abs_rad=float(np.quantile(np.abs(phase_change[support]),.99)),
       second_burst_phase_median_abs_rad=float(np.median(np.abs(second_change[support]))),
       second_burst_phase_p99_abs_rad=float(np.quantile(np.abs(second_change[support]),.99))),
  evidence_sha256={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},
  limitations=["Same paired output grid and reference-derived row mapping; not an independent ground correspondence.",
   "Finite nonzero support is diagnostic, not an independent calibrated secondary validity mask.",
   "Duplicate-overlap phase is a diagnostic; no scientific acceptance threshold is applied."])
 out=OUT/"cross-epoch-overlap-comparison.json"
 if out.exists():raise ValueError("Refusing overwrite")
 out.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
 print(json.dumps({"pairs":report["shared_finite_nonzero_pairs"],"metrics":results,"phase_change":report["change_in_cross_epoch_ifg"]},indent=2))
if __name__=="__main__":main()
