import json, zipfile, xml.etree.ElementTree as ET
from pathlib import Path
archive=Path(r"E:\project_insar\SWEPOS_2024_10epochs_20261208\validation_runtime\full_slc_snap_esd_20261209\S1A_IW_SLC__1SDV_20240105T051424_20240105T051451_051967_064784_04EC.zip")
with zipfile.ZipFile(archive) as z:
    names=[n for n in z.namelist() if "/annotation/" in n.lower() and "iw2-slc-vv-" in n.lower()
           and "/calibration/" not in n.lower() and "/annotation/calibration/" not in n.lower()]
    print("annotation_files",len(names),names)
    records=[]
    for name in names:
        root=ET.fromstring(z.read(name))
        bursts=[x for x in root.iter() if x.tag.split("}")[-1]=="burst"]
        if bursts:
            times=[]
            for i,b in enumerate(bursts,1):
                t=next((c.text for c in b.iter() if c.tag.split("}")[-1]=="azimuthTime"),None)
                times.append({"snap_index_1based":i,"azimuth_time":t})
            records.append({"file":name,"bursts":times})
    print(json.dumps(records,indent=2))
