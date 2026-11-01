"""Read small annotation-supported measurement windows from all 11 January SAFEs."""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
from osgeo import gdal


def refuse_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.bind"}:
        raise RuntimeError("Local SAFE window read cannot access the network")


sys.addaudithook(refuse_network)
gdal.UseExceptions()
gdal.SetConfigOption("GDAL_NUM_THREADS", "1")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def one_text(root, name: str) -> str:
    nodes = [node for node in root.iter() if local_name(node.tag) == name]
    if not nodes or not (nodes[0].text or "").strip():
        raise ValueError(f"Missing annotation field: {name}")
    return (nodes[0].text or "").strip()


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: read_p11_january_safe_valid_windows_isce2.py SAFE_ROOT REPORT")
    safe_root, report_path = map(Path, sys.argv[1:])
    if report_path.exists():
        raise RuntimeError("Fresh evidence report required; existing evidence is preserved")
    window_height, window_width = 8, 32
    results = []
    for safe in sorted(safe_root.glob("*/*.SAFE")):
        annotations = list((safe / "annotation").glob("*.xml"))
        measurements = list((safe / "measurement").glob("*.tiff"))
        if len(annotations) != 1 or len(measurements) != 1:
            raise RuntimeError(f"{safe.name}: expected one annotation and one measurement TIFF")
        annotation, measurement = annotations[0], measurements[0]
        xml = ET.parse(annotation).getroot()
        lines_per_burst = int(one_text(xml, "linesPerBurst"))
        bursts = [node for node in xml.iter() if local_name(node.tag) == "burst"]
        if len(bursts) != 2:
            raise RuntimeError(f"{safe.name}: expected exactly two bursts")
        dataset = gdal.Open(str(measurement), gdal.GA_ReadOnly)
        if dataset is None:
            raise RuntimeError(f"GDAL could not open {measurement}")
        band = dataset.GetRasterBand(1)
        raster_width, raster_height = dataset.RasterXSize, dataset.RasterYSize
        block_width, block_height = band.GetBlockSize()
        band_type = gdal.GetDataTypeName(band.DataType)
        if band_type != "CInt16" or dataset.RasterCount != 1 or raster_height != 2 * lines_per_burst:
            raise RuntimeError(f"Unexpected raster layout for {safe.name}")
        windows = []
        touched_rows = set()
        for burst_index, burst in enumerate(bursts):
            first = np.fromstring(next(n.text or "" for n in burst if local_name(n.tag) == "firstValidSample"), dtype=int, sep=" ")
            last = np.fromstring(next(n.text or "" for n in burst if local_name(n.tag) == "lastValidSample"), dtype=int, sep=" ")
            if len(first) != lines_per_burst or len(last) != lines_per_burst:
                raise RuntimeError(f"{safe.name}: valid-sample vector length differs from linesPerBurst")
            local_top = (lines_per_burst - window_height) // 2
            row_slice = slice(local_top, local_top + window_height)
            low = int(np.max(first[row_slice]))
            high = int(np.min(last[row_slice]))
            if low < 0 or high - low + 1 < window_width:
                raise RuntimeError(f"{safe.name}: no shared annotation-supported window in burst {burst_index}")
            column = (low + high - window_width + 1) // 2
            row = burst_index * lines_per_burst + local_top
            array = band.ReadAsArray(column, row, window_width, window_height)
            if array is None or array.shape != (window_height, window_width):
                raise RuntimeError(f"{safe.name}: incomplete GDAL read in burst {burst_index}")
            finite = np.isfinite(array)
            if not bool(finite.all()):
                raise RuntimeError(f"{safe.name}: non-finite complex samples in burst {burst_index}")
            windows.append({"burst_index": burst_index, "global_top_row": row,
                            "local_top_row": local_top, "left_column": column,
                            "window_shape_rows_columns": [window_height, window_width],
                            "annotation_supported_sample_positions": int(array.size),
                            "outside_annotation_support_positions": 0,
                            "finite_values": int(finite.sum()),
                            "nonzero_values_inside_annotation_support": int(np.count_nonzero(array)),
                            "window_sha256": hashlib.sha256(array.tobytes(order="C")).hexdigest()})
            touched_rows.update(range(row, row + window_height))
            del array
        results.append({"safe_name": safe.name, "annotation_sha256": sha256(annotation),
                        "measurement_relative_path": str(measurement.relative_to(safe)),
                        "measurement_bytes_on_disk": measurement.stat().st_size,
                        "raster_dimensions": [raster_height, raster_width],
                        "band_type": band_type, "gdal_block_dimensions": [block_width, block_height],
                        "unique_rows_requested": len(touched_rows),
                        "sample_values_in_touched_gdal_blocks": len(touched_rows) * block_width * block_height,
                        "windows": windows})
        band = None
        dataset = None
    if len(results) != 11:
        raise RuntimeError(f"Expected eleven SAFE measurements, found {len(results)}")
    report = {"checked_at_utc": datetime.now(timezone.utc).isoformat(),
              "status": "ISCE2_GDAL_VALID_SAMPLE_WINDOWS_READ_FOR_ALL_JANUARY_SAFES",
              "scientific_readiness": "NOT_VALIDATED",
              "runtime": {"python": sys.version.split()[0], "gdal_version": gdal.VersionInfo(),
                          "reader": "osgeo.gdal Dataset.ReadAsArray"},
              "inputs": results,
              "execution_boundary": {"safe_count": len(results), "bursts_sampled": sum(len(x["windows"]) for x in results),
                                     "window_dimensions": [window_height, window_width],
                                     "requested_sample_values_total": sum(sum(w["annotation_supported_sample_positions"] for w in x["windows"]) for x in results),
                                     "sample_values_in_touched_gdal_blocks": sum(x["sample_values_in_touched_gdal_blocks"] for x in results),
                                     "measurement_tiffs_opened_read_only": True, "whole_tiff_scan": False,
                                     "physical_bytes_read_from_disk_measured": False,
                                     "network_requests": 0, "full_stack_executed": False},
              "limitations": ["Two 8x32 valid-sample windows per SAFE were read; GDAL uses full-width row blocks, so more samples may be decoded than requested.",
                              "Selected complex samples establish payload-reader compatibility only, not full TIFF integrity, spatial continuity, phase/ESD or scientific quality."]}
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "safes": len(results),
                      "bursts": report["execution_boundary"]["bursts_sampled"],
                      "samples": report["execution_boundary"]["requested_sample_values_total"],
                      "report": str(report_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
