from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import numpy as np

C = 299_792_458.0
UTC = dt.timezone.utc
SNAP_MJD2000_EPOCH = dt.datetime(2000, 1, 1, tzinfo=UTC)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def tag(node):
    return node.tag.split("}")[-1]


def name(node):
    return node.attrib.get("name", "")


def child(parent, wanted):
    return next((node for node in parent if tag(node) == "MDElem" and name(node) == wanted), None)


def descendant(parent, wanted):
    return next((node for node in parent.iter() if tag(node) == "MDElem" and name(node) == wanted), None)


def attr(parent, wanted, default=None):
    if parent is None:
        return default
    return next(((node.text or "").strip() for node in parent
                 if tag(node) == "MDATTR" and name(node) == wanted), default)


def desc_attr(parent, wanted, default=None):
    if parent is None:
        return default
    return next(((node.text or "").strip() for node in parent.iter()
                 if tag(node) == "MDATTR" and name(node) == wanted), default)


def operator_graph_summary(path: Path):
    root = ET.parse(path).getroot()
    selected = []
    for node in (item for item in root.iter() if item.tag.split("}")[-1] == "node"):
        operator = next((e.text.strip() for e in node if e.tag.split("}")[-1] == "operator" and e.text), None)
        if operator not in ("Read", "TOPSAR-Split", "Apply-Orbit-File", "Back-Geocoding",
                            "Enhanced-Spectral-Diversity", "Write"):
            continue
        params = next((e for e in node if e.tag.split("}")[-1] == "parameters"), None)
        parameters = {}
        if params is not None:
            parameters = {e.tag.split("}")[-1]: (e.text or "").strip() for e in params}
        sources = next((e for e in node if e.tag.split("}")[-1] == "sources"), None)
        source_refs = [] if sources is None else [
            {e.tag.split("}")[-1]: e.attrib.get("refid")} for e in sources
        ]
        selected.append({"id": node.attrib.get("id"), "operator": operator,
                         "sources": source_refs, "parameters": parameters})
    return {"version": next(((e.text or "").strip() for e in root if e.tag.split("}")[-1] == "version"), None),
            "nodes": selected}


def parse_utc(value):
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def snap_time_seconds(value):
    """Match ProductData.UTC.getMJD()*86400, whose epoch is 2000-01-01.

    Preserve SNAP's day/second/microsecond operation order. Conventional
    MJD1858 is a different coordinate convention and loses more precision
    when the two large second counts are subtracted.
    """
    elapsed = parse_utc(value) - SNAP_MJD2000_EPOCH
    mjd2000 = elapsed.days + (1.0 / 86400.0) * (
        elapsed.seconds + (1.0 / 1_000_000.0) * elapsed.microseconds
    )
    return mjd2000 * 86400.0


def int_array(text):
    return [int(v) for v in re.findall(r"-?\d+", text)]


def float_array(text):
    return [float(v) for v in re.findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", text)]


def metadata(crop_dim: Path, metadata_dim: Path):
    crop_root = ET.parse(crop_dim).getroot()
    meta_root = ET.parse(metadata_dim).getroot()
    original = descendant(meta_root, "Original_Product_Metadata")
    annotation = child(original, "annotation")
    swath = next((e for e in annotation if tag(e) == "MDElem" and "iw2-slc-vv" in name(e).lower()), None)
    product = child(swath, "product")
    # Sentinel-1 SAFE nests imageInformation under imageAnnotation.
    image = descendant(product, "imageInformation")
    timing = child(product, "swathTiming")
    burst_list = child(timing, "burstList")
    lines = int(attr(timing, "linesPerBurst"))
    samples = int(attr(timing, "samplesPerBurst"))
    az_dt = float(attr(image, "azimuthTimeInterval"))
    burst_meta = []
    for burst in (e for e in burst_list if tag(e) == "MDElem" and name(e) == "burst"):
        first = int_array(attr(child(burst, "firstValidSample"), "firstValidSample"))
        last = int_array(attr(child(burst, "lastValidSample"), "lastValidSample"))
        good = [i for i, value in enumerate(first) if value != -1]
        burst_meta.append({
            "azimuth_time": attr(burst, "azimuthTime"),
            "time_seconds_mjd_double": snap_time_seconds(attr(burst, "azimuthTime")),
            "first_valid_sample": first,
            "last_valid_sample": last,
            "first_valid_line": good[0],
            "last_valid_line": good[0] + len(good) - 1,
            "valid_line_count": len(good),
            "first_pixel_for_overlap_utils": next(v for v in first if v != -1),
            "last_pixel_for_overlap_utils": next(v for v in last if v != -1),
        })
    if len(burst_meta) != 2 or any(len(b["first_valid_sample"]) != lines for b in burst_meta):
        raise ValueError("Expected two bursts with complete 1519-entry valid-sample arrays")

    overlap_raw = int((burst_meta[0]["time_seconds_mjd_double"] + (lines - 1) * az_dt -
                       burst_meta[1]["time_seconds_mjd_double"]) / az_dt)
    invalid_top = lines - burst_meta[0]["last_valid_line"] - 1
    invalid_bottom = burst_meta[1]["first_valid_line"]
    height = overlap_raw - invalid_top - invalid_bottom
    y_top = lines - invalid_top - height
    y_bottom = lines + invalid_bottom
    x0 = max(b["first_pixel_for_overlap_utils"] for b in burst_meta)
    xlast = min(b["last_pixel_for_overlap_utils"] for b in burst_meta)
    width = xlast - x0 + 1
    block_width, remainder = divmod(width, 10)

    subset = descendant(crop_root, "SubsetInfo")
    crop = {key: int(attr(subset, "SubRegion." + key)) for key in ("x", "y", "width", "height")}
    nodes = []
    graph = descendant(crop_root, "Processing_Graph")
    if graph is not None:
        for node in graph.iter():
            if tag(node) != "MDElem" or not name(node).startswith("node."):
                continue
            direct = {name(e): (e.text or "").strip() for e in node if tag(e) == "MDATTR"}
            params = child(node, "parameters")
            parameters = {name(e): (e.text or "").strip() for e in params} if params is not None else {}
            nodes.append({"id": direct.get("id"), "operator": direct.get("operator"),
                          "module_version": direct.get("moduleVersion"), "parameters": parameters})
    if any(n["operator"] == "Enhanced-Spectral-Diversity" for n in nodes):
        raise ValueError("Crop graph contains ESD and cannot be treated as pre-ESD")

    general = child(product, "generalAnnotation")
    info = child(general, "productInformation")
    fm_list = child(general, "azimuthFmRateList")
    fm0 = next(e for e in fm_list if tag(e) == "MDElem")
    fm0_index = 0  # Sentinel1Utils indexes this list with burstIndex; overlap 0 uses entry 0.
    fm_poly = float_array(attr(child(fm0, "azimuthFmRatePolynomial"), "azimuthFmRatePolynomial"))
    return {
        "lines_per_burst": lines, "samples_per_burst": samples, "azimuth_time_interval_s": az_dt,
        "time_coordinate_convention": {
            "name": "SNAP ProductData.UTC MJD2000 seconds",
            "epoch_utc": "2000-01-01T00:00:00Z",
            "formula": "(days + (1/86400)*(seconds + (1/1000000)*microseconds))*86400",
            "input_precision": "annotation UTC parsed to integer microseconds",
            "source": "SNAP13 ProductData.UTC.getMJD; blob 2e5267d03533694fc21ca0d3c7307c87bc82b812",
        },
        "burst_metadata": burst_meta,
        "burst_start_delta_lines_float": (burst_meta[1]["time_seconds_mjd_double"] -
                                          burst_meta[0]["time_seconds_mjd_double"]) / az_dt,
        "raw_overlap_lines": overlap_raw, "trimmed_invalid_lines": [invalid_top, invalid_bottom],
        "overlap_height": height, "top_y_global": [y_top, y_top + height],
        "bottom_y_global": [y_bottom, y_bottom + height],
        "top_y_crop_local": [y_top - crop["y"], y_top + height - crop["y"]],
        "bottom_y_crop_local": [y_bottom - crop["y"], y_bottom + height - crop["y"]],
        "range_x_half_open": [x0, xlast + 1], "overlap_width": width,
        "block_width_floor": block_width, "unused_trailing_samples": remainder,
        "crop_source_region": crop, "crop_graph_nodes": nodes,
        "band_parameters": {
            "slant_range_time_first_pixel_s": float(attr(image, "slantRangeTime")),
            "range_pixel_spacing_m": float(attr(image, "rangePixelSpacing")),
            "radar_frequency_hz": float(attr(info, "radarFrequency")),
            "azimuth_steering_rate_deg_s": float(attr(info, "azimuthSteeringRate")),
            "product_first_line_utc_time": attr(image, "productFirstLineUtcTime"),
            "product_last_line_utc_time": attr(image, "productLastLineUtcTime"),
            "fm_rate_list_count": int(attr(fm_list, "count")),
            "fm_record_used_for_overlap_zero": {"index_zero_based": fm0_index,
                               "burst_index": 0, "selection_rule": "Sentinel1Utils computeRangeDependentDopplerRate indexes azimuthFmRateList by burst index",
                               "azimuth_time": attr(fm0, "azimuthTime"),
                               "t0_s": float(attr(fm0, "t0")), "coefficients": fm_poly},
        },
    }


def snap_coherence(reference_i, reference_q, secondary_i, secondary_q):
    """Pinned SpectralDiversityOp.computeCoherence float32 products/row-major double sums."""
    mi, mq, si, sq = [np.asarray(a, dtype=np.float32)
                      for a in (reference_i, reference_q, secondary_i, secondary_q)]
    mul = lambda a, b: np.multiply(a, b, dtype=np.float32)
    add = lambda a, b: np.add(a, b, dtype=np.float32)
    sub = lambda a, b: np.subtract(a, b, dtype=np.float32)
    raw = (add(mul(mi, si), mul(mq, sq)), sub(mul(mq, si), mul(mi, sq)),
           add(mul(mi, mi), mul(mq, mq)), add(mul(si, si), mul(sq, sq)))
    h, w = mi.shape
    sums = [np.zeros((h, w), dtype=np.float64) for _ in raw]
    count = np.zeros((h, w), dtype=np.int32)
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            r0, r1 = max(0, -dy), min(h, h - dy)
            c0, c1 = max(0, -dx), min(w, w - dx)
            dst = (slice(r0, r1), slice(c0, c1))
            src = (slice(r0 + dy, r1 + dy), slice(c0 + dx, c1 + dx))
            for accumulator, values in zip(sums, raw):
                accumulator[dst] += values[src]
            count[dst] += 1
    out = np.zeros((h, w), dtype=np.float64)
    sr, si_, spm, sps = sums
    valid = (count > 0) & (spm != 0.0) & (sps != 0.0)
    real_mean, imag_mean = sr[valid] / count[valid], si_[valid] / count[valid]
    ref_mean, sec_mean = spm[valid] / count[valid], sps[valid] / count[valid]
    out[valid] = np.sqrt((real_mean**2 + imag_mean**2) / (ref_mean * sec_mean))
    return out


def ifg(mi, mq, si, sq):
    mi, mq, si, sq = [np.asarray(a, dtype=np.float64) for a in (mi, mq, si, sq)]
    # Preserve primitive real/imaginary signed zeros, as SNAP's Java arrays do.
    # Building complex values with real + 1j*imag may turn -0.0 into +0.0,
    # which changes atan2 at a zero-amplitude double difference by pi.
    result = np.empty(mi.shape, dtype=np.complex128)
    result.real = mi * si + mq * sq
    result.imag = mq * si - mi * sq
    return result


def array_hash(array):
    return hashlib.sha256(np.ascontiguousarray(array).view(np.uint8)).hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--crop-dim", type=Path, required=True)
    p.add_argument("--metadata-dim", type=Path, required=True)
    p.add_argument("--crop-data", type=Path, required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--source-snapshot", type=Path, required=True)
    p.add_argument("--orbit-speed-mps", type=float, required=True)
    p.add_argument("--orbit-speed-evidence", type=Path, required=True)
    p.add_argument("--operator-graph", type=Path, required=True)
    p.add_argument("--historical-block-log", type=Path, required=True)
    p.add_argument("--post-esd-dim", type=Path, required=True)
    args = p.parse_args()
    for path in (args.crop_dim, args.metadata_dim, args.orbit_speed_evidence, args.operator_graph,
                 args.historical_block_log, args.post_esd_dim):
        if not path.is_file():
            raise FileNotFoundError(path)
    source_paths = {name: args.source_snapshot / name for name in
                    ("OverlapUtils.java", "Sentinel1Utils.java", "SpectralDiversityOp.java")}
    missing_source = [path for path in source_paths.values() if not path.is_file()]
    if missing_source:
        raise FileNotFoundError(f"Pinned SNAP source snapshot is incomplete: {missing_source}")
    out = args.output_dir.resolve()
    if out.exists() and any(out.iterdir()):
        p.error("--output-dir must be new or empty; old artifacts will not be overwritten")
    out.mkdir(parents=True, exist_ok=True)
    geo = metadata(args.crop_dim, args.metadata_dim)
    orbit_evidence = json.loads(args.orbit_speed_evidence.read_text(encoding="utf-8"))
    expected_source_speed = float(orbit_evidence["source_orbit_velocity"]["speed_mps"])
    if not math.isclose(args.orbit_speed_mps, expected_source_speed, rel_tol=0.0, abs_tol=1.0e-9):
        raise ValueError(f"Orbit speed {args.orbit_speed_mps} does not match SNAP-derived source midpoint speed {expected_source_speed}")
    crop = geo["crop_source_region"]
    top_y, bottom_y = geo["top_y_crop_local"], geo["bottom_y_crop_local"]
    if min(top_y + bottom_y) < 0 or max(top_y + bottom_y) > crop["height"]:
        raise ValueError("Global-to-local overlap rectangles do not fit the crop")
    block_index = 4
    block_width = geo["block_width_floor"]
    block_x = [geo["range_x_half_open"][0] + block_index * block_width,
               geo["range_x_half_open"][0] + (block_index + 1) * block_width]
    if block_x[0] < crop["x"] or block_x[1] > crop["x"] + crop["width"]:
        raise ValueError("Block range does not fit crop")
    local_x = [block_x[0] - crop["x"], block_x[1] - crop["x"]]

    specs = {
        "reference_i": ("i_IW2_VV_mst_08Aug2024", ">i2", 2, 2),
        "reference_q": ("q_IW2_VV_mst_08Aug2024", ">i2", 2, 2),
        "secondary_i": ("i_IW2_VV_slv1_20Aug2024", ">f4", 4, 4),
        "secondary_q": ("q_IW2_VV_slv1_20Aug2024", ">f4", 4, 4),
    }
    width, height = crop["width"], crop["height"]
    selected, input_files = {}, {}
    for key, (band, dtype, snap_type, bytes_per_sample) in specs.items():
        img, hdr = args.crop_data / (band + ".img"), args.crop_data / (band + ".hdr")
        if not img.is_file() or not hdr.is_file():
            raise FileNotFoundError(f"Missing actual I/Q band file/header: {img}")
        header_text = hdr.read_text(encoding="ascii", errors="replace").lower()
        expected = [f"samples = {width}", f"lines = {height}", "bands = 1", "data type = " + str(snap_type),
                    "interleave = bsq", "byte order = 1", "header offset = 0"]
        if any(text not in header_text for text in expected):
            raise ValueError(f"{band}: ENVI header does not match expected dims/type/endian")
        expected_bytes = width * height * bytes_per_sample
        if img.stat().st_size != expected_bytes:
            raise ValueError(f"{band}: actual bytes {img.stat().st_size}, expected {expected_bytes}")
        raster = np.memmap(img, dtype=dtype, mode="r", shape=(height, width))
        selected[key + "_top"] = np.asarray(raster[top_y[0]:top_y[1], local_x[0]:local_x[1]]).copy()
        selected[key + "_bottom"] = np.asarray(raster[bottom_y[0]:bottom_y[1], local_x[0]:local_x[1]]).copy()
        input_files[band] = {"img": str(img), "img_sha256": sha256(img), "bytes": img.stat().st_size,
                             "dtype": "int16" if snap_type == 2 else "float32",
                             "byte_order": "big-endian", "header": str(hdr), "header_sha256": sha256(hdr)}
    h, w = geo["overlap_height"], block_width
    if any(v.shape != (h, w) for v in selected.values()):
        raise ValueError("Extracted arrays differ from SNAP rectangle dimensions")

    # Both masks below describe the reference acquisition's burst grid.
    # Keep historical keys for replay compatibility, but do not interpret
    # secondary_bottom as a secondary source/interpolation-support mask.
    first_valid_masks = {}
    for key, burst_i, y_global in (("reference_top", 0, geo["top_y_global"]),
                                   ("secondary_bottom", 1, geo["bottom_y_global"])):
        burst = geo["burst_metadata"][burst_i]
        line0 = y_global[0] - burst_i * geo["lines_per_burst"]
        line_ids = np.arange(line0, line0 + h)
        first = np.asarray(burst["first_valid_sample"], dtype=np.int32)[line_ids, None]
        last = np.asarray(burst["last_valid_sample"], dtype=np.int32)[line_ids, None]
        x = np.arange(block_x[0], block_x[1], dtype=np.int32)[None, :]
        first_valid_masks[key] = (x >= first) & (x <= last)
    common_valid = first_valid_masks["reference_top"] & first_valid_masks["secondary_bottom"]

    top_ifg = ifg(selected["reference_i_top"], selected["reference_q_top"],
                  selected["secondary_i_top"], selected["secondary_q_top"])
    bottom_ifg = ifg(selected["reference_i_bottom"], selected["reference_q_bottom"],
                     selected["secondary_i_bottom"], selected["secondary_q_bottom"])
    # Pinned call: estimateESDPhase(blockRectangle2, blockRectangle1) => top IFG * conj(bottom IFG).
    dd_complex = ifg(top_ifg.real, top_ifg.imag, bottom_ifg.real, bottom_ifg.imag)
    phase = np.angle(dd_complex).astype(np.float64).ravel(order="C")
    coherence = snap_coherence(selected["reference_i_top"], selected["reference_q_top"],
                               selected["secondary_i_top"], selected["secondary_q_top"])
    raw_weights = np.where(coherence > 0.3, coherence, 0.0).ravel(order="C")
    coherence = coherence.ravel(order="C")

    pars = geo["band_parameters"]
    speed = args.orbit_speed_mps
    wavelength = C / pars["radar_frequency_hz"]
    krot = 2.0 * speed * math.radians(pars["azimuth_steering_rate_deg_s"]) / wavelength
    fm = pars["fm_record_used_for_overlap_zero"]
    c0, c1, c2 = fm["coefficients"]
    dt_az = geo["azimuth_time_interval_s"]
    t_cycle = (geo["lines_per_burst"] - geo["raw_overlap_lines"]) * dt_az
    source_range_indices = block_index * block_width + np.arange(block_width, dtype=np.int32)
    slrt = pars["slant_range_time_first_pixel_s"] + 2.0 * source_range_indices * pars["range_pixel_spacing_m"] / C
    dtr = slrt - fm["t0_s"]
    ka = c0 + c1 * dtr + c2 * dtr**2
    doppler_rate = ka * krot / (ka - krot)
    spec_row = doppler_rate * t_cycle
    spectral = np.tile(spec_row, h).astype(np.float64)
    full_x = np.arange(geo["samples_per_burst"], dtype=np.float64)
    all_slrt = pars["slant_range_time_first_pixel_s"] + 2.0 * full_x * pars["range_pixel_spacing_m"] / C
    all_dt = all_slrt - fm["t0_s"]
    all_ka = c0 + c1 * all_dt + c2 * all_dt**2
    all_spec = (all_ka * krot / (all_ka - krot)) * t_cycle
    search_boundary = 0.5 / (dt_az * float(np.max(all_spec)))

    top_line_offsets = np.arange(*geo["top_y_global"], dtype=np.int32)
    bottom_line_offsets = np.arange(*geo["bottom_y_global"], dtype=np.int32) - geo["lines_per_burst"]
    top_azimuth_times = (geo["burst_metadata"][0]["time_seconds_mjd_double"] + top_line_offsets * dt_az)
    bottom_azimuth_times = (geo["burst_metadata"][1]["time_seconds_mjd_double"] + bottom_line_offsets * dt_az)
    physical_range_times = (pars["slant_range_time_first_pixel_s"] +
                            2.0 * np.arange(block_x[0], block_x[1], dtype=np.float64) *
                            pars["range_pixel_spacing_m"] / C)
    spectral_range_times = (pars["slant_range_time_first_pixel_s"] +
                            2.0 * source_range_indices.astype(np.float64) *
                            pars["range_pixel_spacing_m"] / C)

    log_lines = args.historical_block_log.read_text(encoding="utf-8").splitlines()
    nonempty_log_lines = [line.strip() for line in log_lines if line.strip()]
    shifts = [float(v) for v in nonempty_log_lines[0].split()]
    if len(shifts) != 10:
        raise ValueError("Historical SNAP log must contain exactly ten block shifts")
    overall_line = next((line for line in nonempty_log_lines if line.startswith("Mean azimuth shift")), None)
    if overall_line is None or "=" not in overall_line:
        raise ValueError("Historical SNAP log is missing its overall mean shift line")
    historical_overall = float(overall_line.split("=", 1)[1].strip())

    post_root = ET.parse(args.post_esd_dim).getroot()
    post_dir = args.post_esd_dim.with_suffix(".data")
    hrefs = [node.attrib.get("href") for node in post_root.iter() if tag(node) == "DATA_FILE_PATH"]
    href_status = [{"href": href, "exists": (args.post_esd_dim.parent / href).exists()} for href in hrefs]
    post_files = [node for node in post_dir.iterdir() if node.is_file() and re.match(r"^[iq]_IW2_VV_(mst|slv)", node.name)] if post_dir.is_dir() else []
    post_items = [node.name for node in post_dir.iterdir()] if post_dir.is_dir() else []
    operator_graph_text = args.operator_graph.read_text(encoding="utf-8", errors="replace")
    operator_graph = operator_graph_summary(args.operator_graph)
    esd_graph_nodes = [node for node in operator_graph["nodes"] if node["operator"] == "Enhanced-Spectral-Diversity"]
    esd_graph_parameters = esd_graph_nodes[0]["parameters"] if esd_graph_nodes else {}

    arrays_out = {
        **selected,
        "reference_ifg_top": top_ifg.astype(np.complex128).ravel(order="C"),
        "reference_ifg_bottom": bottom_ifg.astype(np.complex128).ravel(order="C"),
        "double_difference_complex": dd_complex.astype(np.complex128).ravel(order="C"),
        "dd_phase_rad": phase,
        "coherence_snap_5x5": coherence,
        "raw_linear_weights": raw_weights,
        "spectral_separation_hz": spectral,
        "source_spectral_range_indices": source_range_indices,
        "global_range_x": np.arange(block_x[0], block_x[1], dtype=np.int32),
        "physical_iq_slant_range_time_s": physical_range_times,
        "spectral_source_slant_range_time_s": spectral_range_times,
        "reference_top_global_y": np.arange(*geo["top_y_global"], dtype=np.int32),
        "secondary_bottom_global_y": np.arange(*geo["bottom_y_global"], dtype=np.int32),
        "reference_top_crop_local_y": np.arange(*top_y, dtype=np.int32),
        "secondary_bottom_crop_local_y": np.arange(*bottom_y, dtype=np.int32),
        "reference_top_azimuth_time_seconds_mjd_double": top_azimuth_times,
        "secondary_bottom_azimuth_time_seconds_mjd_double": bottom_azimuth_times,
        "reference_top_valid_mask": first_valid_masks["reference_top"],
        "secondary_bottom_valid_mask": first_valid_masks["secondary_bottom"],
        "common_valid_mask": common_valid,
        "azimuth_time_interval_s": np.asarray(dt_az, dtype=np.float64),
    }
    npz = out / "dense_overlap0_block4_arrays_20261212.npz"
    np.savez_compressed(npz, **arrays_out)
    N = len(phase)
    sum_w = float(np.sum(raw_weights, dtype=np.float64))
    sum_r = float(np.sum(raw_weights * np.cos(phase), dtype=np.float64))
    sum_i = float(np.sum(raw_weights * np.sin(phase), dtype=np.float64))
    sum_wdf = float(np.sum(raw_weights * spectral, dtype=np.float64))
    result = {
        "mode": "dense_array_replay", "live_operator_capture": False, "scientific_acceptance": False,
        "source_commit": "6387edc05608223129712f67e1eb2bd18ba8c34c",
        "source_snapshot": {name: {"path": str(path.resolve()), "sha256": sha256(path)}
                            for name, path in source_paths.items()},
        "source_to_installed_jar_cryptographic_mapping": False,
        "inputs": {
            "pre_esd_crop_dim": str(args.crop_dim), "pre_esd_crop_dim_sha256": sha256(args.crop_dim),
            "metadata_donor_dim": str(args.metadata_dim), "metadata_donor_dim_sha256": sha256(args.metadata_dim),
            "band_files": input_files,
            "band_semantics": "master I/Q signed int16 big-endian, secondary I/Q float32 big-endian; BSQ, scale=1, offset=0; NoData=0 flag enabled",
            "orbit_speed_mps": speed, "orbit_speed_evidence": str(args.orbit_speed_evidence),
            "orbit_speed_evidence_sha256": sha256(args.orbit_speed_evidence),
            "orbit_speed_validation": {
                "matches_installed_snap_OrbitStateVectors": True,
                "orbit_class_jar": orbit_evidence["orbit_class_jar"],
                "orbit_class_jar_sha256": orbit_evidence["orbit_class_jar_sha256"],
                "source_product_line_time_midpoint": orbit_evidence["source_orbit_velocity"],
            },
        },
        "geometry": geo,
        "block": {
            "index_zero_based": block_index, "display_ordinal_one_based": block_index + 1,
            "rectangles": {
                "top_global_y_half_open": geo["top_y_global"], "top_crop_local_y_half_open": top_y,
                "bottom_global_y_half_open": geo["bottom_y_global"], "bottom_crop_local_y_half_open": bottom_y,
                "range_x_half_open": block_x,
            },
            "azimuth_time_coordinate_seconds_mjd_double": {
                "top_first_last": [float(top_azimuth_times[0]), float(top_azimuth_times[-1])],
                "bottom_first_last": [float(bottom_azimuth_times[0]), float(bottom_azimuth_times[-1])],
                "snap_time_model": "burst azimuthTime + burst-local line offset * azimuthTimeInterval",
            },
            "range_time_coordinate_seconds": {
                "physical_iq_first_last": [float(physical_range_times[0]), float(physical_range_times[-1])],
                "spectral_source_first_last": [float(spectral_range_times[0]), float(spectral_range_times[-1])],
                "slant_range_time_model": "first pixel slantRangeTime + 2 * sample * rangePixelSpacing / c",
            },
            "flatten_order": "row-major; range/sample varies fastest within each azimuth row",
            "N_full_including_zero_weights": N,
            "zero_weight_count": int(np.count_nonzero(raw_weights == 0.0)),
            "positive_weight_count": int(np.count_nonzero(raw_weights > 0.0)),
            "sum_raw_linear_weights": sum_w, "weights_normalized": False,
            "support_mask_provenance": {
                "metadata_acquisition": "reference Original_Product_Metadata",
                "reference_top_valid_mask": "reference burst 0 annotation valid-sample support",
                "secondary_bottom_valid_mask": "legacy key: reference burst 1 annotation support, not secondary source validity",
                "common_valid_mask": "intersection of the two reference annotation masks",
                "secondary_source_or_interpolation_support_verified": False,
                "finite_or_nonzero_iq_mask_included": False,
                "weights_modified_by_these_masks": False,
                "legacy_bottom_coordinate_keys": "secondary_bottom_* names denote reference burst 1 target-grid coordinates; not secondary acquisition time",
            },
            "valid_sample_mask_counts": {
                "top": int(first_valid_masks["reference_top"].sum()),
                "bottom": int(first_valid_masks["secondary_bottom"].sum()),
                "common": int(common_valid.sum()),
            },
            "coherence": {
                "window": [5, 5], "edges": "clipped to each block rectangle",
                "type_semantics": "I/Q promoted to float32; cross-products and powers computed in float32; row-major window sums accumulated in double",
                "nodata": "No explicit NoData omission in pinned computeCoherence; zero powers leave gamma=0",
                "threshold_strict": 0.3, "linear_weight": "gamma if gamma > 0.3, otherwise zero",
                "eligible_count": int(np.count_nonzero(coherence > 0.3)),
                "coherence_min": float(np.min(coherence)), "coherence_max": float(np.max(coherence)),
            },
            "double_difference": {
                "formula": "angle((M_top * conj(S_top)) * conj(M_bottom * conj(S_bottom)))",
                "phase_sign_matches_estimateESDPhase_call_order": True,
                "weighted_resultant_at_zero": math.hypot(sum_r, sum_i) / sum_w if sum_w else 0.0,
                "weighted_phase_angle_at_zero_rad": math.atan2(sum_i, sum_r) if sum_w else 0.0,
            },
            "spectral_separation": {
                "source_formula": "Ka=c0+c1*dt+c2*dt^2; dopplerRate=Ka*krot/(Ka-krot); spectralSeparation=dopplerRate*(L-overlapLines)*azimuthTimeInterval",
                "burst_index_for_overlap": 0, "fm_rate_annotation_index": fm["index_zero_based"],
                "fm_rate_annotation_time": fm["azimuth_time"],
                "fm_rate_list_count": pars["fm_rate_list_count"],
                "krot_rad_per_s2": krot, "cycle_time_s": t_cycle,
                "source_range_indices_half_open": [int(source_range_indices[0]), int(source_range_indices[-1] + 1)],
                "physical_iq_range_indices_half_open": block_x,
                "source_range_index_minus_iq_origin": int(source_range_indices[0] - block_x[0]),
                "indexing_behavior": "Pinned chopSpectralSeparation uses blockIndex*blockWidth+column and omits overlapRectangle.x; preserved exactly",
                "values_hz_minmax": [float(spectral.min()), float(spectral.max())],
                "search_boundary_pixels_from_full_spectral_vector": search_boundary,
                "source_k_reference_rad_per_pixel_minmax": [
                    float(np.min(-2.0 * math.pi * spectral * dt_az)),
                    float(np.max(-2.0 * math.pi * spectral * dt_az)),
                ],
            },
            "average_python_vectorized_precheck": {
                "full_N_denominator": N, "raw_weights_normalized": False,
                "sum_weighted_spectral_separation": sum_wdf,
                "avg_df_dc_as_source_sum_div_N_hz": sum_wdf / N,
                "shift_pixels": math.atan2(sum_i, sum_r) /
                    (2.0 * math.pi * (sum_wdf / N) * dt_az),
                "note": "The final Python scalar and installed Java values are added by the method-probe run.",
            },
            "historical_snap_log": {
                "path": str(args.historical_block_log), "sha256": sha256(args.historical_block_log),
                "ten_block_shifts_pixels": shifts, "block4_logged_shift_pixels": shifts[4],
                "logged_overall_applied_shift_pixels": historical_overall,
                "historical_input_identity_proven": False,
            },
            "full_height_product_provenance": {
                "descriptor": str(args.post_esd_dim),
                "doNotWriteTargetBands": desc_attr(post_root, "doNotWriteTargetBands"),
                "operator_graph_sidecar": str(args.operator_graph),
                "graph_sha256": sha256(args.operator_graph),
                "graph_version": operator_graph["version"],
                "graph_contains_ESD": bool(esd_graph_nodes),
                "graph_ESD_parameters": esd_graph_parameters,
                "graph_contains_explicit_doNotWriteTargetBands": "doNotWriteTargetBands" in esd_graph_parameters,
                "graph_has_write_esd_node": any(node["id"] == "WriteESD" for node in operator_graph["nodes"]),
                "producing_graph_relevant_nodes": operator_graph["nodes"],
                "band_href_checks": href_status,
                "actual_iq_files_in_data_folder": [node.name for node in post_files],
                "data_folder_items": post_items,
                "actual_iq_raster_files_complete": len(post_files) >= 4,
                "decision": "configured to run ESD and write the ESD product, but actual I/Q values and applied corrections cannot be checked because the four referenced raster files are missing; descriptor says doNotWriteTargetBands=false while sidecar graph omits that default-valued parameter",
            },
        },
        "array_sha256": {key: array_hash(value) for key, value in arrays_out.items()},
        "npz": {"path": str(npz), "sha256": sha256(npz), "bytes": npz.stat().st_size},
    }
    manifest = out / "dense_overlap0_block4_manifest_20261212.json"
    manifest.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"status": "completed", "mode": result["mode"], "live_operator_capture": False,
                      "N": N, "zero_weights": result["block"]["zero_weight_count"],
                      "sum_weights": sum_w, "weighted_resultant": result["block"]["double_difference"]["weighted_resultant_at_zero"],
                      "vectorized_shift_precheck": result["block"]["average_python_vectorized_precheck"]["shift_pixels"],
                      "historical_block4": shifts[4], "npz": str(npz), "manifest": str(manifest)}))


if __name__ == "__main__":
    main()
