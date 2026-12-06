"""Offline real burst2safe.burst2stack integration using tiny test-only Sentinel TIFF/XML."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET

XFDU_NS = "urn:ccsds:schema:xfdu:1"
SAFE_NS = "http://www.esa.int/safe/sentinel-1.0"
UPSTREAM_VERSION = "2.0.3"


def _add(parent, path: str, text: str | None = None, **attrs):
    node = parent
    for component in path.split("/"):
        found = node.find(component)
        if found is None:
            found = ET.SubElement(node, component)
        node = found
    node.attrib.update({key: str(value) for key, value in attrs.items()})
    if text is not None:
        node.text = str(text)
    return node


def _write_ci16_tiff(path: Path, *, width: int = 8, height: int = 8, seed: int = 1) -> None:
    """Write a tiny uncompressed complex-int16 TIFF with one row per strip."""
    strip_bytes = []
    for row in range(height):
        values = bytearray()
        for column in range(width):
            values.extend(struct.pack("<hh", seed + row + column, 3 + column - row))
        strip_bytes.append(bytes(values))
    strip_count = len(strip_bytes)
    entry_count, ifd_offset = 11, 8
    extra_start = ifd_offset + 2 + entry_count * 12 + 4
    image_start = extra_start + 8 * strip_count
    offsets, cursor = [], image_start
    for block in strip_bytes:
        offsets.append(cursor)
        cursor += len(block)
    tags = [
        (256, 4, 1, width), (257, 4, 1, height), (258, 3, 1, 32),
        (259, 3, 1, 1), (262, 3, 1, 1), (273, 4, strip_count, extra_start),
        (277, 3, 1, 1), (278, 4, 1, 1),
        (279, 4, strip_count, extra_start + 4 * strip_count),
        (284, 3, 1, 1), (339, 3, 1, 5),
    ]
    with path.open("xb") as stream:
        stream.write(struct.pack("<2sHIH", b"II", 42, ifd_offset, entry_count))
        for tag, kind, count, value in tags:
            stream.write(struct.pack("<HHI", tag, kind, count))
            if kind == 3 and count == 1:
                stream.write(struct.pack("<H", value) + b"\0\0")
            else:
                stream.write(struct.pack("<I", value))
        stream.write(struct.pack("<I", 0))
        stream.write(struct.pack("<" + str(strip_count) + "I", *offsets))
        stream.write(struct.pack("<" + str(strip_count) + "I", *(len(block) for block in strip_bytes)))
        for block in strip_bytes:
            stream.write(block)


def _product_annotation(swath: str, burst_times: list[str]) -> ET.Element:
    lines_per_burst, samples_per_burst = 8, 8
    start, stop = burst_times[0], burst_times[-1]
    product = ET.Element("product")
    ads = ET.SubElement(product, "adsHeader")
    for name, value in {
        "missionId": "S1A", "productType": "SLC", "polarisation": "VV",
        "mode": "IW", "swath": swath, "startTime": start,
        "stopTime": stop, "imageNumber": "001",
    }.items():
        _add(ads, name, value)

    quality = ET.SubElement(product, "qualityInformation")
    _add(quality, "productQualityIndex", "1.0")
    _add(quality, "qualityDataList", count=0)

    general = ET.SubElement(product, "generalAnnotation")
    _add(general, "productInformation/platformHeading", "0.0")
    for name in ("downlinkInformationList", "orbitList", "attitudeList",
                 "rawDataAnalysisList", "replicaInformationList", "noiseList",
                 "terrainHeightList", "azimuthFmRateList"):
        _add(general, name, count=0)

    image = ET.SubElement(product, "imageAnnotation")
    info = ET.SubElement(image, "imageInformation")
    for name, value in {
        "productFirstLineUtcTime": start, "productLastLineUtcTime": stop,
        "productComposition": "Slice", "sliceNumber": "1", "numberOfLines": 16,
        "numberOfSamples": samples_per_burst, "azimuthPixelSpacing": "1.0",
        "azimuthTimeInterval": "0.0001",
    }.items():
        _add(info, name, value)
    _add(info, "sliceList", count=0)
    for path in ("imageStatistics/outputDataMean/re", "imageStatistics/outputDataMean/im",
                 "imageStatistics/outputDataStdDev/re", "imageStatistics/outputDataStdDev/im"):
        _add(info, path, "0.0")
    processing = ET.SubElement(image, "processingInformation")
    input_dimensions = _add(processing, "inputDimensionsList", count=1)
    dimension = ET.SubElement(input_dimensions, "inputDimension")
    _add(dimension, "time", start)

    doppler = ET.SubElement(product, "dopplerCentroid")
    dc_list = _add(doppler, "dcEstimateList", count=1)
    dc = ET.SubElement(dc_list, "dcEstimate")
    _add(dc, "azimuthTime", start)
    antenna = ET.SubElement(product, "antennaPattern")
    antenna_list = _add(antenna, "antennaPatternList", count=1)
    pattern = ET.SubElement(antenna_list, "antennaPattern")
    _add(pattern, "azimuthTime", start)

    timing = ET.SubElement(product, "swathTiming")
    _add(timing, "linesPerBurst", lines_per_burst)
    _add(timing, "samplesPerBurst", samples_per_burst)
    burst_list = _add(timing, "burstList", count=len(burst_times))
    for index, time_value in enumerate(burst_times):
        burst = ET.SubElement(burst_list, "burst")
        _add(burst, "azimuthTime", time_value)
        _add(burst, "azimuthAnxTime", 1000 + index)
        _add(burst, "byteOffset", 0)
        _add(burst, "firstValidSample", "0 0 0 0 0 0 0 0", count=lines_per_burst)
        _add(burst, "lastValidSample", "7 7 7 7 7 7 7 7", count=lines_per_burst)

    geo = ET.SubElement(product, "geolocationGrid")
    point_list = _add(geo, "geolocationGridPointList", count=4)
    points = ((0, 0, 10.0, 45.0, burst_times[0]),
              (0, 8, 11.0, 45.0, burst_times[0]),
              (16, 0, 10.0, 46.0, burst_times[-1]),
              (16, 8, 11.0, 46.0, burst_times[-1]))
    for line, pixel, longitude, latitude, time_value in points:
        point = ET.SubElement(point_list, "geolocationGridPoint")
        _add(point, "azimuthTime", time_value)
        _add(point, "line", line)
        _add(point, "pixel", pixel)
        _add(point, "latitude", latitude)
        _add(point, "longitude", longitude)
        _add(point, "height", 100.0)
    conversion = ET.SubElement(product, "coordinateConversion")
    _add(conversion, "coordinateConversionList", count=0)
    merging = ET.SubElement(product, "swathMerging")
    _add(merging, "swathMergeList", count=0)
    return product


def _write_parent_xml(path: Path, parent_id: str, date_label: str, burst_times: list[str]) -> None:
    combined = ET.Element("combinedMetadata")
    manifest = ET.SubElement(combined, "manifest")
    xfdu = ET.SubElement(manifest, f"{{{XFDU_NS}}}XFDU", {"version": "1.0"})
    section = ET.SubElement(xfdu, "metadataSection")
    processing = ET.SubElement(section, "metadataObject", {"ID": "processing"})
    ET.SubElement(processing, f"{{{SAFE_NS}}}processing", {
        "name": "SLC Processing", "stop": f"{date_label}T00:10:00.000000"})
    ET.SubElement(processing, f"{{{SAFE_NS}}}software", {
        "name": "Sentinel-1 IPF", "version": "2.60"})
    for identity in ("platform", "measurementOrbitReference", "generalProductInformation",
                     "acquisitionPeriod", "s1Level1ProductSchema", "s1Level1NoiseSchema",
                     "s1Level1CalibrationSchema", "s1ObjectTypesSchema",
                     "s1Level1MeasurementSchema", "s1Level1ProductPreviewSchema",
                     "s1Level1QuicklookSchema", "s1MapOverlaySchema"):
        ET.SubElement(section, "metadataObject", {"ID": identity})
    frame = ET.SubElement(section, "metadataObject", {"ID": "measurementFrameSet"})
    _add(frame, "measurementFrameSet/footPrint/coordinates", "10,45 11,45 11,46 10,46 10,45")

    metadata = ET.SubElement(combined, "metadata")
    for swath in ("IW1", "IW2", "IW3"):
        wrapper = ET.SubElement(metadata, "product")
        _add(wrapper, "swath", swath)
        _add(wrapper, "polarisation", "VV")
        content = ET.SubElement(wrapper, "content")
        for annotation_child in _product_annotation(swath, burst_times):
            content.append(annotation_child)
    for kind in ("noise", "calibration"):
        wrapper = ET.SubElement(metadata, kind)
        _add(wrapper, "swath", "IW2")
        _add(wrapper, "polarisation", "VV")
        content = ET.SubElement(wrapper, "content")
        ads = ET.SubElement(content, "adsHeader")
        _add(ads, "startTime", burst_times[0])
        _add(ads, "stopTime", burst_times[-1])
        _add(ads, "imageNumber", "001")
        if kind == "noise":
            values = _add(content, "noiseVectorList", count=1)
            vector = ET.SubElement(values, "noiseVector")
            _add(vector, "noiseSensingTime", burst_times[0])
            _add(vector, "line", "0")
            _add(vector, "pixel", "0")
            _add(vector, "noiseLut", "1.0")
        else:
            _add(content, "calibrationInformation")
            values = _add(content, "calibrationVectorList", count=1)
            vector = ET.SubElement(values, "calibrationVector")
            _add(vector, "azimuthTime", burst_times[0])
            _add(vector, "line", "0")
            _add(vector, "pixel", "0")
            _add(vector, "sigmaNought", "1.0")
    ET.ElementTree(combined).write(path, encoding="utf-8", xml_declaration=True)


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _make_plan(root: Path) -> tuple[Path, Path, dict]:
    cache = root / "asset-cache"
    output = root / "stack-output"
    cache.mkdir(parents=True)
    output.mkdir()
    epochs = []
    required = ["045_123456_IW2", "045_123457_IW2"]
    declared_epochs = ((0, "20240101", 30000, "A001"), (1, "20240113", 30001, "A002"))
    for epoch_index, date_label, absolute_orbit, data_take in declared_epochs:
        day = f"{date_label[:4]}-{date_label[4:6]}-{date_label[6:8]}"
        parent_id = (f"S1A_IW_SLC__1SSV_{date_label}T000000_{date_label}T000002_"
                     f"{absolute_orbit:06d}_{data_take}")
        burst_times = [f"{day}T00:00:00.000000", f"{day}T00:00:01.000000"]
        xml_path = cache / f"{parent_id}_VV.xml"
        _write_parent_xml(xml_path, parent_id, day, burst_times)
        scenes, assets = [], []
        for index, (burst_id, time_value, second) in enumerate(zip((123456, 123457), burst_times, (0, 1), strict=True)):
            granule = f"S1_{burst_id}_IW2_{date_label}T00000{second}_VV_ABCD-BURST"
            tiff_path = cache / f"{granule}.tiff"
            _write_ci16_tiff(tiff_path, seed=epoch_index * 100 + index + 1)
            acquired_at = f"{day}T00:00:{second:02d}+00:00"
            scene = {
                "granule_id": granule, "parent_slc_id": parent_id,
                "subswath": "IW2", "polarization": "VV", "burst_index": index,
                "full_burst_id": required[index], "platform": "S1A", "direction": "DESCENDING",
                "relative_orbit": 45, "absolute_orbit": absolute_orbit,
                "acquired_at": acquired_at,
            }
            for kind, path, suffix, filename in (
                ("tiff", tiff_path, ".tiff", granule + ".tiff"),
                ("xml", xml_path, ".xml", parent_id + "_VV.xml"),
            ):
                url = (f"https://sentinel1-burst.asf.alaska.edu/{parent_id}/IW2/VV/{index}{suffix}")
                digest = _hash(path)
                asset = {"source_url": url, "filename": filename, "kind": kind,
                    "bytes": path.stat().st_size, "sha256": digest,
                    "path": str(path.resolve()), "cache_hit": True}
                assets.append(asset)
                scene.update({kind + "_url": url, kind + "_filename": filename,
                    kind + "_path": str(path.resolve()), kind + "_sha256": digest,
                    kind + "_bytes": path.stat().st_size})
            scenes.append(scene)
        epoch_dir = output / f"epoch-{epoch_index:04d}"
        epoch_dir.mkdir()
        epochs.append({
            "epoch_index": epoch_index, "acquisition_id": date_label,
            "absolute_orbit": absolute_orbit, "platform": "S1A",
            "acquired_at": f"{day}T00:00:00+00:00",
            "output_dir": str(epoch_dir.resolve()), "scenes": scenes,
            "assets": sorted(assets, key=lambda item: item["source_url"]),
        })
    plan = {
        "schema_version": "asf-burst2stack-input/1", "plan_hash": "c" * 64,
        "stack_index": 0, "stack_key": "synthetic-offline-runtime-integration",
        "processing_aoi": {"type": "Polygon", "coordinates": [[[10, 45], [11, 45],
            [11, 46], [10, 46], [10, 45]]]},
        "allowed_input_roots": [str(cache.resolve()), str(output.resolve())],
        "mode": "IW", "start_date": "2024-01-01", "end_date": "2024-01-13",
        "stack": {"direction": "DESCENDING", "relative_orbit": 45, "subswath": "IW2",
            "polarization": "VV", "required_full_burst_ids": required},
        "runtime_manifest": {"schema_version": "insar-monitor-asf-runtime/1",
            "manifest_sha256": "a" * 64, "upstream_version": UPSTREAM_VERSION,
            "upstream_commit": "b5436cea79885bf95bc49114060b906392741917",
            "platform": "windows-x86_64", "python_version": "3.12.10",
            "gdal_version": "3.10.0", "proj_version": "9.5.1",
            "upstream_source_sha256": "b" * 64,
            "license_file_git_blobs": {"LICENSE": "48c47bb0f19ff0269069b637d670470dc6c5df1b",
                "CITATION.cff": "753c1039baf0677f69dd6873b7f3c84221360770"}},
        "epochs": epochs,
    }
    plan_path = output / "stack-plan.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    return plan_path, output, plan


def _inventory(root: Path) -> dict[str, str]:
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            result[path.relative_to(root).as_posix()] = _hash(path)
    return result


def _run_integration(asf_python: Path, worker_script: Path, root: Path, timeout: float) -> dict:
    plan_path, output, plan = _make_plan(root)
    completed = subprocess.run(
        [str(asf_python), "-I", "-B", str(worker_script), "--stack-plan", str(plan_path),
         "--work-dir", str(output)],
        cwd=output, env=os.environ.copy(), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, shell=False,
    )
    if completed.returncode:
        raise RuntimeError(f"real pinned ASF worker failed ({completed.returncode}); stdout={completed.stdout[-3000:]}; stderr={completed.stderr[-3000:]}")
    lines = [line for line in completed.stdout.splitlines() if line.startswith("{") and line.endswith("}")]
    if not lines:
        raise RuntimeError("real pinned ASF worker returned no completion receipt")
    receipt = json.loads(lines[-1])
    if (receipt.get("status") != "ASF_BURST2STACK_COMPLETE"
            or receipt.get("upstream_version") != UPSTREAM_VERSION
            or receipt.get("network_allowed") is not False
            or receipt.get("epoch_indices") != [0, 1]
            or len(receipt.get("outputs", [])) != 2):
        raise RuntimeError("real pinned ASF worker receipt differs from the prepared epoch plan")
    epoch_records = []
    for epoch in plan["epochs"]:
        epoch_dir = Path(epoch["output_dir"])
        marker_path = epoch_dir / "burst2stack-complete.json"
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        safe_path = epoch_dir / marker["safe_name"]
        receipt_output = next((item for item in receipt["outputs"]
            if item.get("epoch_index") == epoch["epoch_index"]), None)
        if receipt_output != {"epoch_index": epoch["epoch_index"],
                "safe_name": safe_path.name, "safe_path": str(safe_path.resolve())}:
            raise RuntimeError("worker stdout receipt path differs from the completed SAFE")
        if (marker.get("epoch_index") != epoch["epoch_index"]
                or marker.get("acquisition_id") != epoch["acquisition_id"]
                or marker.get("plan_hash") != plan["plan_hash"]
                or marker.get("granule_ids") != [scene["granule_id"] for scene in epoch["scenes"]]
                or marker.get("inputs") != epoch["assets"]
                or not (safe_path / "manifest.safe").is_file()
                or not list((safe_path / "measurement").glob("*.tiff"))
                or not list((safe_path / "annotation").glob("*.xml"))):
            raise RuntimeError("SAFE output path or per-epoch inventory does not match the selected plan")
        epoch_records.append({"epoch_index": epoch["epoch_index"], "safe_path": str(safe_path.resolve()),
            "input_assets": len(marker["inputs"]), "granule_ids": marker["granule_ids"],
            "safe_inventory_sha256": hashlib.sha256(json.dumps(_inventory(safe_path),
                sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
            "safe_files": len(_inventory(safe_path))})
    return {"status": "REAL_PINNED_BURST2SAFE_INTEGRATION_PASSED",
        "upstream_version": receipt["upstream_version"], "worker_receipt": receipt,
        "epochs": epoch_records, "network_started": False, "scientific_acceptance": False}


def run(asf_python: Path | str, worker_script: Path | str, *, output_root: Path | str | None = None,
        timeout: float = 180.0) -> dict:
    asf_python = Path(asf_python).resolve(strict=True)
    worker_script = Path(worker_script).resolve(strict=True)
    if output_root is None:
        with tempfile.TemporaryDirectory(prefix="a6-") as temporary:
            return _run_integration(asf_python, worker_script, Path(temporary), timeout)
    root = Path(output_root).resolve()
    if root.exists():
        raise FileExistsError("Integration output root must be new")
    root.mkdir(parents=True)
    return _run_integration(asf_python, worker_script, root, timeout)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asf-python", type=Path, required=True)
    parser.add_argument("--worker-script", type=Path, required=True)
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--timeout", type=float, default=180.0)
    args = parser.parse_args(argv)
    result = run(args.asf_python, args.worker_script, output_root=args.output_root, timeout=args.timeout)
    print(json.dumps(result, ensure_ascii=True, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
