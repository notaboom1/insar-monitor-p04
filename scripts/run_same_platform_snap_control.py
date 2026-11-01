"""Bounded local SNAP diagnostic for retained Jan-01/Jan-13 sources.

No Apply-Orbit-File or data-download node. Original public EOF vectors are
injected into a separate DIMAP metadata copy; source arrays remain immutable.
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from defusedxml import ElementTree as ET
from xml.etree import ElementTree as WRITE_ET

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import file_sha256
from insar_monitor.multiburst_runner import _tree_bytes
from insar_monitor.sample_equality import compare_safe_snap_split_samples

base = repo / "work/snap-windows-pair-20261009"
control = repo / "work/same-platform-control-20261011"
root = control / "snap-v3"
pair = repo / "work/controlled-third-epoch-20261011-73aad3b91d4348a4b71abd94f32aca54/pair"
gpt = Path(r"C:\Program Files\esa-snap\bin\gpt.exe")


def graph(path, nodes):
    tree = WRITE_ET.Element("graph", id="same_platform_diagnostic")
    WRITE_ET.SubElement(tree, "version").text = "1.0"
    for name, operator, sources, parameters in nodes:
        node = WRITE_ET.SubElement(tree, "node", id=name)
        WRITE_ET.SubElement(node, "operator").text = operator
        if sources:
            items = WRITE_ET.SubElement(node, "sources")
            for i, source in enumerate(sources):
                WRITE_ET.SubElement(items, "sourceProduct" if i == 0 else "sourceProduct."+str(i), refid=source)
        params = WRITE_ET.SubElement(node, "parameters")
        for key, value in parameters.items():
            WRITE_ET.SubElement(params, key).text = str(value)
    WRITE_ET.ElementTree(tree).write(path, encoding="utf-8", xml_declaration=True)


def run(path, log, deadline):
    started = time.monotonic()
    with log.open("xb") as console:
        process = subprocess.Popen([str(gpt), str(path), "-c", "512M", "-q", "2"], cwd=root, stdin=subprocess.DEVNULL, stdout=console, stderr=subprocess.STDOUT)
        try:
            while True:
                code = process.poll()
                if time.monotonic() >= deadline or _tree_bytes(root) > 1024**3 or shutil.disk_usage(root).free < 512*1024**2:
                    raise RuntimeError("Local SNAP deadline/output/disk limit reached")
                if code is not None:
                    if code:
                        raise RuntimeError("Local SNAP diagnostic failed; retained local log")
                    return {"exit_code":code, "elapsed_seconds":round(time.monotonic()-started,3)}
                time.sleep(1)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def inject_original_eof(source, target, eof):
    tree = ET.parse(source)
    document = tree.getroot()
    md = document.find("Dataset_Sources/MDElem[@name='metadata']/MDElem[@name='Abstracted_Metadata']")
    vectors = md.find("MDElem[@name='Orbit_State_Vectors']")
    prototype = copy.deepcopy(list(vectors)[0])
    fields = {n.get("name"): n for n in md.findall("MDATTR")}
    months = dict(zip("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), range(1,13)))
    day, month, rest = fields["first_line_time"].text.split("-",2)
    first = datetime.fromisoformat(f"{rest[:4]}-{months[month]:02d}-{int(day):02d}T{rest[5:]}").replace(tzinfo=timezone.utc)
    original = ET.parse(eof).getroot()
    selected = []
    for node in original.findall("Data_Block/List_of_OSVs/OSV"):
        stamp = datetime.fromisoformat(node.findtext("UTC").removeprefix("UTC=")).replace(tzinfo=timezone.utc)
        if -120 <= (stamp-first).total_seconds() <= 180:
            for key in ("X","Y","Z","VX","VY","VZ"):
                if node.find(key).get("unit") != ("m" if key in ("X","Y","Z") else "m/s"):
                    raise ValueError("Unexpected precise-orbit units")
            selected.append((stamp,node))
    if len(selected) < 8:
        raise ValueError("Too few original EOF vectors near selected input")
    for node in list(vectors):
        vectors.remove(node)
    for i, (stamp, original_node) in enumerate(selected):
        node = copy.deepcopy(prototype)
        node.set("name", "orbit_vector"+str(i+1))
        values = {n.get("name"):n for n in node.findall("MDATTR")}
        values["time"].text = stamp.strftime("%d-%b-%Y %H:%M:%S.%f").upper()
        for key, tag in zip(("x_pos","y_pos","z_pos","x_vel","y_vel","z_vel"),("X","Y","Z","VX","VY","VZ")):
            values[key].text = original_node.findtext(tag)
        vectors.append(node)
    fields["orbit_state_vector_file"].text = "OFFLINE_EOF_DIAGNOSTIC " + eof.name
    WRITE_ET.ElementTree(document).write(target, encoding="utf-8", xml_declaration=True)
    return {"mode":"ORIGINAL_EOF_VECTORS_IN_NEW_METADATA_COPY_NOT_APPLY_ORBIT_FILE", "vectors":len(selected), "source_dimap_sha256":file_sha256(source), "eof_sha256":file_sha256(eof), "new_dimap_sha256":file_sha256(target)}


def main():
    root.mkdir(exist_ok=False)
    deadline = time.monotonic()+900
    result = {"scientific_readiness":"NOT_VALIDATED", "steps":{}, "network_nodes":[], "processing_scope":"LOCAL_DIAGNOSTIC_NOT_PRODUCTION_P1_2"}
    try:
        if not gpt.is_file():
            raise ValueError("Installed SNAP gpt unavailable")
        safes = [repo / "work/s13/input.SAFE"]
        copy_evidence = json.loads((repo / "work/s13/copy-evidence.json").read_text(encoding="utf-8"))
        for entry in copy_evidence["files"]:
            relative = Path(entry["file"])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("Unsafe retained copy path")
            copied = safes[0] / relative
            if copied.stat().st_size != entry["bytes"] or file_sha256(copied) != entry["sha256"]:
                raise ValueError("Retained short SAFE copy changed")
        result["short_copy_evidence_sha256"] = file_sha256(repo / "work/s13/copy-evidence.json")
        if len(safes) != 1:
            raise ValueError("Exactly one retained secondary SAFE required")
        manifest = safes[0]/"manifest.safe"
        result["input_manifest_sha256"] = file_sha256(manifest)
        read_graph = root/"read-source.xml"
        source = root/"secondary-source.dim"
        graph(read_graph, [("Read","Read",[],{"file":str(manifest)}),("Write","Write",["Read"],{"file":str(source),"formatName":"BEAM-DIMAP"})])
        result["steps"]["read_source"] = run(read_graph, root/"read-source.log", deadline)
        measurements = list(safes[0].glob("measurement/*.tiff"))
        data = root/"secondary-source.data"
        equality = compare_safe_snap_split_samples(measurements[0], data/"i_IW2_VV.img", data/"q_IW2_VV.img")
        atomic_json(root/"source-equality.json", equality)
        if equality["mismatching_complex_samples"]:
            raise ValueError("SNAP source read changed raw I/Q")
        orbit_info = json.loads((control/"orbit-provenance.json").read_text(encoding="utf-8"))
        eof = Path(orbit_info["eof_path"])
        if file_sha256(eof) != orbit_info["eof_sha256"]:
            raise ValueError("Original precise EOF changed")
        secondary = root/"secondary-eof.dim"
        result["orbit_metadata_copy"] = inject_original_eof(source, secondary, eof)
        # One exact cached tile, read by name without archive path extraction.
        dem_zip = Path.home()/".snap/auxdata/dem/SRTM 3Sec/srtm_43_02.zip"
        geoid_zip = Path.home()/".snap/auxdata/dem/egm96/ww15mgh_b.zip"
        if not geoid_zip.is_file():
            raise ValueError("Cached EGM96 unavailable; no automatic download")
        dem = root/"srtm_43_02.tif"
        with ZipFile(dem_zip) as archive:
            member = archive.getinfo("srtm_43_02.tif")
            if member.file_size > 128*1024**2:
                raise ValueError("Cached DEM exceeds local bound")
            with archive.open(member) as inp, dem.open("xb") as out:
                shutil.copyfileobj(inp, out, length=1024**2)
        result["terrain_sha256"] = {str(p):file_sha256(p) for p in (dem,dem_zip,geoid_zip)}
        output = root/"back-geocoded-aoi.dim"
        parameters = {"demName":"External DEM", "externalDEMFile":str(dem), "externalDEMNoDataValue":-32768, "maskOutAreaWithoutElevation":"true", "resamplingType":"BISINC_5_POINT_INTERPOLATION", "outputRangeAzimuthOffset":"true", "outputDerampDemodPhase":"true", "disableReramp":"true"}
        reference = base/"reference-orbit.dim"
        result["reference_dimap_sha256"] = file_sha256(reference)
        crop_graph = root/"back-geocoding-aoi.xml"
        graph(crop_graph, [("Reference","Read",[],{"file":str(reference)}),("Secondary","Read",[],{"file":str(secondary)}),("BackGeocoding","Back-Geocoding",["Reference","Secondary"],parameters),("Crop","Subset",["BackGeocoding"],{"region":"10950,780,600,210","copyMetadata":"true"}),("Write","Write",["Crop"],{"file":str(output),"formatName":"BEAM-DIMAP"})])
        result["steps"]["back_geocoding"] = run(crop_graph,root/"back-geocoding.log",deadline)
        result["status"] = "LOCAL_SAME_PLATFORM_SNAP_CONTROL_COMPLETED_NOT_PHASE_ACCEPTED"
        result["output_dimap_sha256"] = file_sha256(output)
        result["output_bytes"] = _tree_bytes(root)
    except Exception as error:
        result["status"] = "FAILED"
        result["error_type"] = type(error).__name__
        result["error"] = str(error)
        result["partial_output_preserved"] = True
    atomic_json(root/"execution.json",result)
    print(json.dumps({"status":result["status"],"report":str(root/"execution.json")}))
    if result["status"] == "FAILED":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
