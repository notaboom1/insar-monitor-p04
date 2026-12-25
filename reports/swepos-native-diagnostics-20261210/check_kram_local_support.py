from __future__ import annotations
import csv, hashlib, json, math, sys, time
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from pyproj import Geod

REPO=Path(r"E:\project_insar\workspace\insar_monitor_codex_handoff\insar-monitor-p04")
DATA=Path(r"E:\project_insar\SWEPOS_2024_10epochs_20261208")
SRC=Path(r"E:\project_insar\workspace\SWEPOS_validation_Codex_2026-12-06_FULL (1)\SWEPOS_validation_Codex_2026-12-06_FULL\catalog\originals\calibration_sites_export\KRAM-AT_targets.csv")
ENGINE=DATA/"B2S"/"swepos-short-baseline-20240105-20240117-20261210"/"native-geometry-unwrap-20261210"
OUT=REPO/"reports"/"swepos-native-diagnostics-20261210"
TARGET_ID="KRAM-CR-0029"
GEOD=Geod(ellps="WGS84")
with SRC.open(encoding="utf-8-sig",newline="") as f:
    matches=[r for r in csv.DictReader(f) if r["target_id"]==TARGET_ID]
if len(matches)!=1: raise RuntimeError(f"Expected one target row, found {len(matches)}")
target=matches[0]
lat0,lon0=float(target["approx_lat"]),float(target["approx_lon"])
burst=ENGINE/"burst_0001"
q=burst/"products"
lat=np.load(q/"latitude.npy",mmap_mode="r",allow_pickle=False)
lon=np.load(q/"longitude.npy",mmap_mode="r",allow_pickle=False)
coh=np.load(q/"coherence.npy",mmap_mode="r",allow_pickle=False)
wrapped=np.load(q/"wrapped.npy",mmap_mode="r",allow_pickle=False)
valid=np.load(q/"valid.npy",mmap_mode="r",allow_pickle=False).astype(bool)
unwrapped=np.load(q/"unwrapped.npy",mmap_mode="r",allow_pickle=False)
components=np.load(q/"connect_component.npy",mmap_mode="r",allow_pickle=False)
cuts=np.load(q/"branch_cuts.npy",mmap_mode="r",allow_pickle=False).astype(bool)
full_valid=np.load(burst/"full"/"valid.npy",mmap_mode="r",allow_pickle=False).astype(bool)
stage=np.load(OUT/"icu_burst1_stage_masks.npz",allow_pickle=False)
shape=valid.shape
full_counts=full_valid[:shape[0]*3,:shape[1]*7].reshape(shape[0],3,shape[1],7).sum(axis=(1,3))
geometric=full_counts>=11
finite_ifg=np.isfinite(wrapped.real)&np.isfinite(wrapped.imag)&(np.abs(wrapped)>0)
finite_coh=np.isfinite(coh)
admitted=valid&finite_ifg&finite_coh&(coh>=0.3)
final=np.isfinite(unwrapped)&(components!=0)
# The 5 km geodesic disk is enclosed by this conservative angular box.
lat_pad=5000/110000+0.001
lon_pad=5000/(110000*max(0.1,math.cos(math.radians(lat0))))+0.001
candidate=np.isfinite(lat)&np.isfinite(lon)&(np.abs(lat-lat0)<=lat_pad)&(np.abs(lon-lon0)<=lon_pad)
rr,cc=np.nonzero(candidate)
_,_,dist=GEOD.inv(np.full(rr.size,lon0),np.full(rr.size,lat0),lon[rr,cc],lat[rr,cc])
metric=((lat.astype(np.float64)-lat0)*110574.0)**2+((lon.astype(np.float64)-lon0)*(111320*math.cos(math.radians(lat0))))**2
metric[~(np.isfinite(lat)&np.isfinite(lon))]=np.inf
flat=int(np.argmin(metric))
near_r,near_c=np.unravel_index(flat,shape)
_,_,near_m=GEOD.inv(lon0,lat0,float(lon[near_r,near_c]),float(lat[near_r,near_c]))
masks={
 "geometric_available":geometric,
 "product_valid":valid,
 "finite_ifg_and_coherence":finite_ifg&finite_coh,
 "admitted_coherence_ge_0_3":admitted,
 "after_branch_cuts_before_min_component":stage["after_branch_cuts_before_min_component_owned_cores"],
 "after_minimum_component":stage["after_minimum_component_before_seam_assembly_owned_cores"],
 "final_unwrapped":final,
}
radii=[]
for radius in (100,250,500,1000,5000):
    take=dist<=radius
    r,c=rr[take],cc[take]
    radii.append({"radius_m":radius,"geocoded_centers":int(take.sum()),
                  "stage_counts":{k:int(v[r,c].sum()) for k,v in masks.items()}})
# Reproduce the production tile containing the target and measure its component size before the 16-pixel filter.
sys.path.insert(0,str(REPO/"src"))
from isce2_s1.icu import icu_unwrap
phase=np.angle(wrapped).astype(np.float64)
ey0,ey1,ex0,ex1=0,shape[0],832,1856
sl=np.s_[ey0:ey1,ex0:ex1]
local_row,local_col=near_r-ey0,near_c-ex0
opts=dict(minimum_coherence=0.3,num_trees=7,max_branch_length=64,pixel_spacing_ratio=1.0,
          seed=0,max_pixels=4_000_000,memory_limit_mb=1024)
small=icu_unwrap(phase[sl],coh[sl],valid=admitted[sl],minimum_component_pixels=1,**opts)
label=int(small.components[local_row,local_col])
component_pixels=int(np.count_nonzero(small.components==label)) if label else 0
small16=icu_unwrap(phase[sl],coh[sl],valid=admitted[sl],minimum_component_pixels=16,**opts)
target_before=bool(np.isfinite(small.phase[local_row,local_col]) and label)
target_after=bool(np.isfinite(small16.phase[local_row,local_col]) and small16.components[local_row,local_col]!=0)
center={
 "row":int(near_r),"column":int(near_c),"distance_m":float(near_m),
 "latitude_deg":float(lat[near_r,near_c]),"longitude_deg":float(lon[near_r,near_c]),
 "geometric_available":bool(geometric[near_r,near_c]),"product_valid":bool(valid[near_r,near_c]),
 "coherence":float(coh[near_r,near_c]),"admitted_coherence_ge_0_3":bool(admitted[near_r,near_c]),
 "finite_interferogram":bool(finite_ifg[near_r,near_c]),
 "branch_cut_stage_kept":bool(stage["after_branch_cuts_before_min_component_owned_cores"][near_r,near_c]),
 "branch_cut_mask_value":bool(cuts[near_r,near_c]),
 "tile_component_label_before_minimum_filter":label,
 "tile_component_pixels_before_minimum_filter":component_pixels,
 "native_component_threshold_pixels":16,
 "survives_component_minimum_in_reproduction":target_after,
 "final_unwrapped_in_production":bool(final[near_r,near_c]),
 "production_component_id":int(components[near_r,near_c]),
 "production_unwrapped_phase_rad":float(unwrapped[near_r,near_c]) if np.isfinite(unwrapped[near_r,near_c]) else None,
}
report={
 "schema_version":"swepos-kram-local-unwrapping-support/1",
 "created_utc":datetime.now(timezone.utc).isoformat(),"pair":"2024-01-05 -> 2024-01-17",
 "point_index":0,"site":"KRAM","target_id":TARGET_ID,"target_coordinate_deg":{"latitude":lat0,"longitude":lon0},
 "coordinate_source":str(SRC),"coordinate_source_sha256":hashlib.sha256(SRC.read_bytes()).hexdigest(),
 "burst_index":1,"burst_id":"095_202604_IW2","roi":"same looked reference-radar grid, shape "+str(list(shape)),
 "nearest_grid_center":center,"radius_support":radii,
 "tile_reproduction":{"tile_extent":[ey0,ey1,ex0,ex1],"tile_shape":[1024,1024],"overlap":64,
   "seed":0,"minimum_coherence":0.3,"minimum_component_pixels":16,"reproduced_component_label":label,
   "component_size_before_filter":component_pixels,"retained_with_minimum_1":target_before,
   "retained_with_minimum_16":target_after},
 "limitations":["Geometry-only IFG; ESD correction was not applied.","This is point-target pixel support, not a displacement or GNSS comparison.","Scientific acceptance remains false."],
 "scientific_acceptance":False,
}
(OUT/"kram_local_support_jan05_jan17.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
print(json.dumps({"nearest_grid_center":center,"radius_support":radii,"output":str(OUT/"kram_local_support_jan05_jan17.json")},indent=2))

