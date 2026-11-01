"""Bounded observed-amplitude diagnostics on within-epoch burst overlap rows."""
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
        raise RuntimeError("Burst-overlap diagnostic cannot access the network")


sys.addaudithook(refuse_network)
gdal.UseExceptions()
gdal.SetConfigOption("GDAL_NUM_THREADS", "1")


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def one_text(node, name: str) -> str:
    found = [item for item in node.iter() if local_name(item.tag) == name]
    if not found or not (found[0].text or "").strip():
        raise ValueError(f"Missing XML field {name}")
    return (found[0].text or "").strip()


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: diagnose_p11_within_epoch_burst_overlap.py SAFE_ROOT REPORT")
    safe_root, report_path = map(Path, sys.argv[1:])
    if report_path.exists():
        raise RuntimeError("Fresh evidence report required; existing evidence is preserved")
    stride = 64
    window_height = 1
    output = []
    for safe in sorted(safe_root.glob("*/*.SAFE")):
        annotation_files = list((safe / "annotation").glob("*.xml"))
        measurements = list((safe / "measurement").glob("*.tiff"))
        if len(annotation_files) != 1 or len(measurements) != 1:
            raise RuntimeError(f"{safe.name}: expected one annotation and one measurement TIFF")
        annotation, measurement = annotation_files[0], measurements[0]
        xml = ET.parse(annotation).getroot()
        line_count = int(one_text(xml, "linesPerBurst"))
        dt = float(one_text(xml, "azimuthTimeInterval"))
        bursts = [node for node in xml.iter() if local_name(node.tag) == "burst"]
        if len(bursts) != 2:
            raise RuntimeError(f"{safe.name}: expected two annotation bursts")
        times = [parse_time(one_text(burst, "azimuthTime")) for burst in bursts]
        first, last = [], []
        for burst in bursts:
            first.append(np.fromstring(one_text(burst, "firstValidSample"), sep=" ", dtype=np.int32))
            last.append(np.fromstring(one_text(burst, "lastValidSample"), sep=" ", dtype=np.int32))
        if any(len(x) != line_count for x in (*first, *last)):
            raise RuntimeError(f"{safe.name}: valid-sample masks do not match linesPerBurst")

        ds = gdal.Open(str(measurement), gdal.GA_ReadOnly)
        if ds is None:
            raise RuntimeError(f"GDAL could not open {measurement}")
        band = ds.GetRasterBand(1)
        width, height = ds.RasterXSize, ds.RasterYSize
        measurement_fingerprint = (measurement.stat().st_size, measurement.stat().st_mtime_ns)
        if height != 2 * line_count or gdal.GetDataTypeName(band.DataType) != "CInt16":
            raise RuntimeError(f"{safe.name}: unexpected combined SAFE raster layout")

        delta_lines = (times[1] - times[0]).total_seconds() / dt
        pairs = []
        for row1 in range(line_count):
            row0 = int(round(delta_lines + row1))
            residual_lines = abs((delta_lines + row1) - row0)
            if not 0 <= row0 < line_count or residual_lines > 0.5000001:
                continue
            row0_start, row1_start = int(first[0][row0]), int(first[1][row1])
            row0_stop, row1_stop = int(last[0][row0]), int(last[1][row1])
            low, high = max(0, row0_start, row1_start), min(width - 1, row0_stop, row1_stop)
            if row0_start < 0 or row1_start < 0 or high < low:
                continue
            pairs.append((row0, row1, low, high, residual_lines))
        if not pairs:
            raise RuntimeError(f"{safe.name}: no same-time rows with common valid range support")

        row0_values = band.ReadAsArray(0, min(p[0] for p in pairs), width,
                                       max(p[0] for p in pairs) - min(p[0] for p in pairs) + 1)
        row1_values = band.ReadAsArray(0, line_count + min(p[1] for p in pairs), width,
                                       max(p[1] for p in pairs) - min(p[1] for p in pairs) + 1)
        start0, start1 = min(p[0] for p in pairs), min(p[1] for p in pairs)
        amp0, amp1 = [], []
        complex0, complex1, line_tags = [], [], []
        total_supported = 0
        residuals = []
        for row0, row1, low, high, residual in pairs:
            columns = np.arange(low, high + 1, stride, dtype=np.int32)
            if not len(columns):
                continue
            a = row0_values[row0 - start0, columns]
            b = row1_values[row1 - start1, columns]
            valid = np.isfinite(a) & np.isfinite(b)
            if not valid.all():
                raise RuntimeError(f"{safe.name}: non-finite samples in valid common support")
            amp0.append(np.log1p(np.abs(a.astype(np.complex64)) ** 2))
            amp1.append(np.log1p(np.abs(b.astype(np.complex64)) ** 2))
            complex0.append(a.astype(np.complex128))
            complex1.append(b.astype(np.complex128))
            line_tags.append(np.full(len(columns), row1, dtype=np.int32))
            total_supported += high - low + 1
            residuals.append(residual)
        a = np.concatenate(amp0)
        b = np.concatenate(amp1)
        if len(a) < 100 or np.std(a) == 0 or np.std(b) == 0:
            raise RuntimeError(f"{safe.name}: insufficient/non-varying amplitude samples")
        ncc = float(np.corrcoef(a, b)[0, 1])
        z0, z1 = np.concatenate(complex0), np.concatenate(complex1)
        phase_valid = (z0 != 0) & (z1 != 0)
        if int(phase_valid.sum()) < 100:
            raise RuntimeError(f"{safe.name}: insufficient nonzero complex overlap samples")
        cross = z1[phase_valid] * np.conj(z0[phase_valid])
        unit = cross / np.abs(cross)
        unit_full = np.zeros(len(z0), dtype=np.complex128)
        unit_full[phase_valid] = unit
        coherent = abs(np.sum(cross)) / np.sqrt(np.sum(np.abs(z0[phase_valid]) ** 2) * np.sum(np.abs(z1[phase_valid]) ** 2))
        phase_bins = []
        tags = np.concatenate(line_tags)
        bin_edges = np.linspace(min(p[1] for p in pairs), max(p[1] for p in pairs) + 1, 9)
        for bin_index in range(8):
            selected = (tags >= bin_edges[bin_index]) & (tags < bin_edges[bin_index + 1]) & phase_valid
            if selected.any():
                phasor = np.mean(unit_full[selected])
                phase_bins.append({"line_bin": bin_index, "sample_count": int(selected.sum()),
                                   "circular_mean_phase_rad": float(np.angle(phasor)),
                                   "unit_phasor_concentration": float(abs(phasor))})
        if measurement_fingerprint != (measurement.stat().st_size, measurement.stat().st_mtime_ns):
            raise RuntimeError(f"{safe.name}: measurement TIFF changed during overlap reads")
        output.append({
            "safe_name": safe.name,
            "annotation_sha256": digest(annotation),
            "measurement_bytes": measurement.stat().st_size,
            "lines_per_burst": line_count,
            "azimuth_time_step_seconds": dt,
            "burst_start_time_difference_seconds": (times[1] - times[0]).total_seconds(),
            "burst_start_time_difference_lines": delta_lines,
            "same_time_line_pairs_with_common_valid_range": len(pairs),
            "common_valid_range_sample_pairs_all_columns": total_supported,
            "sampled_pair_count": int(len(a)),
            "range_sample_stride": stride,
            "median_time_alignment_residual_lines": float(np.median(residuals)),
            "maximum_time_alignment_residual_lines": float(np.max(residuals)),
            "log_power_same_time_same_range_ncc": ncc,
            "raw_overlap_phase_difference": {"formula": "phase(burst1 * conjugate(burst0)); no correction",
                                              "nonzero_pairs": int(phase_valid.sum()),
                                              "circular_mean_rad": float(np.angle(np.mean(unit))),
                                              "unit_phasor_concentration": float(abs(np.mean(unit))),
                                              "circular_rms_about_mean_rad": float(np.sqrt(np.mean(np.angle(unit * np.conj(np.mean(unit))) ** 2))),
                                              "normalized_complex_coherence": float(coherent),
                                              "phase_by_overlap_line_bin": phase_bins},
            "sampled_burst0_log_power_median": float(np.median(a)),
            "sampled_burst1_log_power_median": float(np.median(b)),
            "interpretation": "OBSERVED_AMPLITUDE_OVERLAP_DIAGNOSTIC_NOT_ACCEPTED_SPATIAL_REGISTRATION",
        })
        band = None
        ds = None
        del row0_values, row1_values

    if len(output) != 11:
        raise RuntimeError(f"Expected 11 epoch SAFEs, found {len(output)}")
    result = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "WITHIN_EPOCH_BURST_OVERLAP_AMPLITUDE_PHASE_DIAGNOSTICS_COMPLETED_NOT_ACCEPTANCE",
        "scientific_readiness": "NOT_VALIDATED",
        "method": {"correspondence": "Nearest azimuth-time line in the adjacent burst; same range sample index.",
                   "support": "Intersection of both bursts' annotation firstValidSample/lastValidSample masks.",
                   "amplitude": "log1p(abs(complex sample)^2), zero values retained; every 64th common range sample.",
                   "phase": "Raw wrapped phase(second burst * conjugate(first burst)) on finite nonzero pairs; no deramp or ESD correction.",
                   "windows": "Only overlapping rows from each burst were requested through GDAL."},
        "epochs": output,
        "summary": {"epoch_count": len(output), "min_log_power_ncc": min(x["log_power_same_time_same_range_ncc"] for x in output),
                    "median_log_power_ncc": float(np.median([x["log_power_same_time_same_range_ncc"] for x in output])),
                    "max_log_power_ncc": max(x["log_power_same_time_same_range_ncc"] for x in output)},
        "execution_boundary": {"measurement_tiffs_opened_read_only": True, "full_tiff_scan": False,
                               "network_requests": 0, "phase_or_esd_correction": False,
                               "registration_or_resampling": False, "full_stack_executed": False},
        "limitations": ["Nearest-time and same-range indexing is a candidate mapping; no independent geolocation or observed registration acceptance was applied.",
                        "Raw phase varies with TOPS geometry and burst timing; no acceptance threshold or ESD accuracy is inferred.",
                        "Amplitude correlation and raw phase concentration cannot establish cross-slice continuity or deformation.",
                        "Only valid overlap rows were sampled; this is not complete image or AOI validation."],
    }
    report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "epochs": len(output),
                      "median_log_power_ncc": result["summary"]["median_log_power_ncc"],
                      "range": [result["summary"]["min_log_power_ncc"], result["summary"]["max_log_power_ncc"]],
                      "report": str(report_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
