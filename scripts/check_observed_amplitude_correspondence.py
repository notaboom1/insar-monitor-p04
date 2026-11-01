"""Read-only sparse amplitude correspondence on four retained source bursts.

No radar downloads, complex resampling, phase acceptance or production coregistration.
"""
import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

import numpy as np
import tifffile
from defusedxml import ElementTree as ET

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor.amplitude_diagnostics import normalized_window_search
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import file_sha256

PAIR = repo / "work/controlled-local2safe-v2-20261010/pair-v4"
MAPPING = repo / "work/common-ground-radar-mapping-v2-20261010.json"
PLAN = repo / "work/kyiv-pilot-2km-january-2021-2burst-subset.json"
IMPORT = repo / "work/p11-controlled-input-import-20261010.json"


class Burst:
    def __init__(self, scene, tree, expected, expected_xml):
        entry = tree[scene["parent_slc_id"]][scene["subswath"]][scene["polarization"]][str(scene["burst_index"])]
        self.path = Path(entry["DATA"])
        self.xml = Path(entry["METADATA"])
        if any(p.is_symlink() or p.is_junction() or not p.is_file() for p in (self.path, self.xml)):
            raise ValueError("Missing or linked input")
        self.hash = file_sha256(self.path)
        self.xml_hash = file_sha256(self.xml)
        if self.hash != expected:
            raise ValueError("Source no longer matches retained equality evidence")
        if self.xml_hash != expected_xml:
            raise ValueError("Parent XML no longer matches retained import evidence")
        self.fingerprint = (self.path.stat().st_size, self.path.stat().st_mtime_ns)
        with tifffile.TiffFile(self.path) as product:
            if len(product.pages) != 1:
                raise ValueError("Expected single-page source burst")
            page = product.pages[0]
            if page.compression != 1 or page.is_tiled or page.rowsperstrip != 1 or page.sampleformat != 5 or page.bitspersample != 32 or page.samplesperpixel != 1:
                raise ValueError("Expected uncompressed row-strip complex-int16")
            self.shape = page.shape
            self.offsets = page.dataoffsets
            self.counts = page.databytecounts
            self.dtype = product.byteorder + "i2"
        if self.xml.stat().st_size > 16*1024**2:
            raise ValueError("XML bound exceeded")
        root = ET.parse(self.xml).getroot()
        products = [n for n in root.iter() if n.tag.rsplit("}", 1)[-1] == "product" and "iw2-slc-vv" in n.attrib.get("source_filename", "").lower()]
        if len(products) != 1:
            raise ValueError("Ambiguous parent IW2/VV product")
        node = products[0].find("content/swathTiming/burstList")
        if node is None:
            raise ValueError("Missing parent burst support")
        burst = list(node)[scene["burst_index"]]
        self.first = np.array([int(n) for n in burst.findtext("firstValidSample").split()])
        self.last = np.array([int(n) for n in burst.findtext("lastValidSample").split()])
        if len(self.first) != self.shape[0] or len(self.last) != self.shape[0]:
            raise ValueError("Parent support and source raster shape disagree")
        self.read_bytes = 0

    def window(self, row, col, half_rows, half_cols):
        shape = (2*half_rows+1, 2*half_cols+1)
        power = np.zeros(shape, float)
        valid = np.zeros(shape, bool)
        r0, c0 = row-half_rows, col-half_cols
        with self.path.open("rb") as stream:
            for i in range(shape[0]):
                r = r0+i
                if not 0 <= r < self.shape[0]:
                    continue
                low, high = max(0, c0), min(self.shape[1], c0+shape[1])
                if low >= high:
                    continue
                offset, count = self.offsets[r], self.counts[r]
                if count != 4*self.shape[1] or offset < 0 or offset+count > self.fingerprint[0]:
                    raise ValueError("Invalid row-strip extent")
                stream.seek(offset+4*low)
                raw = stream.read(4*(high-low))
                self.read_bytes += len(raw)
                if len(raw) != 4*(high-low):
                    raise ValueError("Truncated source window")
                iq = np.frombuffer(raw, dtype=self.dtype).reshape(-1, 2).astype(float)
                p = np.sum(iq*iq, axis=1)
                start = low-c0
                power[i, start:start+len(p)] = p
                columns = np.arange(low, high)
                # Zero intensity is a legitimate amplitude. Annotation support,
                # rather than signal magnitude, defines NoData for this test.
                valid[i, start:start+len(p)] = (self.first[r] >= 0) & (columns >= self.first[r]) & (columns <= self.last[r])
        if self.fingerprint != (self.path.stat().st_size, self.path.stat().st_mtime_ns):
            raise ValueError("Source changed during reads")
        return np.log1p(power), valid


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--half-rows", type=int, default=16)
    parser.add_argument("--half-columns", type=int, default=32)
    parser.add_argument("--mapping", type=Path, default=MAPPING)
    parser.add_argument("--pair", type=Path, default=PAIR)
    parser.add_argument("--input-evidence", type=Path, default=IMPORT)
    parser.add_argument("--secondary-date", choices=("20210107", "20210113"), default="20210107")
    args = parser.parse_args()
    if not 4 <= args.half_rows <= 32 or not 8 <= args.half_columns <= 64:
        raise ValueError("Window outside diagnostic bounds")
    if args.mapping.is_symlink() or not args.mapping.is_file() or args.mapping.stat().st_size > 1024**2:
        raise ValueError("Invalid bounded mapping input")
    mapping = json.loads(args.mapping.read_text(encoding="utf-8"))
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    imported = json.loads(args.input_evidence.read_text(encoding="utf-8"))
    hashes = {x["granule"]: x["sha256"] for x in imported["inputs"] if x["kind"] == "tiff"}
    xml_hashes = {x["granule"]: x["sha256"] for x in imported["inputs"] if x["kind"] == "xml"}
    by_id = {s["granule_id"]: s for s in plan["burst_products"]}
    sources = {}
    for side in ("reference", "secondary"):
        tree = json.loads((args.pair / (side+"-inputs.json")).read_text(encoding="utf-8"))
        ids = [g for g in hashes if ("20210101" if side == "reference" else args.secondary_date) in g]
        ids.sort()
        if len(ids) != 2:
            raise ValueError("Expected exact selected two-burst pair")
        sources[side] = [Burst(by_id[g], tree, hashes[g], xml_hashes[g]) for g in ids]
    rows = []
    for sample in mapping["samples"]:
        index = 0 if sample["overlap_side"] == "first_burst" else 1
        reference, secondary = sources["reference"][index], sources["secondary"][index]
        rr, rc = sample["reference_row"], sample["reference_column"]
        sr, sc = round(sample["secondary_row_float"]), round(sample["secondary_column_float"])
        a, am = reference.window(rr, rc, args.half_rows, args.half_columns)
        b, bm = secondary.window(sr, sc, args.half_rows+12, args.half_columns+12)
        result = normalized_window_search(a, b, am, bm)
        reverse = None
        if "best_ncc" in result:
            matched_row = sr + result["best_residual_rows"]
            matched_col = sc + result["best_residual_columns"]
            reverse_template, reverse_mask = secondary.window(matched_row, matched_col, args.half_rows, args.half_columns)
            reverse_search, reverse_search_mask = reference.window(rr, rc, args.half_rows+12, args.half_columns+12)
            reverse = normalized_window_search(reverse_template, reverse_search, reverse_mask, reverse_search_mask)
        control, cm = secondary.window(rr, rc, args.half_rows, args.half_columns)
        same_index = normalized_window_search(a, control, am, cm)
        rows.append({"overlap_side": sample["overlap_side"], "reference_centre": [rr, rc], "predicted_secondary_float": [sample["secondary_row_float"], sample["secondary_column_float"]], "predicted_secondary_rounded": [sr, sc], "reference_ground_longitude_latitude": [sample["ground_longitude"], sample["ground_latitude"]], "same_index_control_ncc": same_index.get("predicted_centre_ncc"), "reverse_search": reverse, **result})
    searched = [r for r in rows if "best_ncc" in r]
    within_epoch = []
    first = [s for s in mapping["samples"] if s["overlap_side"] == "first_burst"]
    second = [s for s in mapping["samples"] if s["overlap_side"] == "second_burst"]
    aoi_controls = mapping.get("point_scope") == "REQUESTED_AOI_INTERIOR_CONTROLS"
    if not aoi_controls and len(first) != len(second):
        raise ValueError("Incomplete duplicate-ground side pairs")
    for a_point, b_point in ([] if aoi_controls else zip(first, second)):
        if max(abs(a_point[k]-b_point[k]) for k in ("ground_longitude", "ground_latitude")) > 1e-8:
            raise ValueError("Duplicate-side points are not the same model ground")
        for side in ("reference", "secondary"):
            centres = [(s["reference_row"], s["reference_column"]) if side == "reference" else (round(s["secondary_row_float"]), round(s["secondary_column_float"])) for s in (a_point, b_point)]
            aa, mask_a = sources[side][0].window(*centres[0], args.half_rows, args.half_columns)
            bb, mask_b = sources[side][1].window(*centres[1], args.half_rows+12, args.half_columns+12)
            within_epoch.append({"epoch": side, "first_burst_centre": centres[0], "second_burst_predicted_centre": centres[1], **normalized_window_search(aa, bb, mask_a, mask_b)})
    result = {"status": "OBSERVED_AMPLITUDE_WINDOW_SEARCH_NOT_ACCEPTED_COREGISTRATION", "scientific_readiness": "NOT_VALIDATED", "window_shape": [2*args.half_rows+1, 2*args.half_columns+1], "search_radius_pixels": 12, "sample_count": len(rows), "searchable_windows": len(searched), "boundary_peak_windows": sum(r["best_at_search_boundary"] for r in searched), "median_best_ncc": float(np.median([r["best_ncc"] for r in searched])) if searched else None, "median_predicted_ncc": float(np.median([r["predicted_centre_ncc"] for r in searched if r["predicted_centre_ncc"] is not None])) if any(r["predicted_centre_ncc"] is not None for r in searched) else None, "median_residual_rows_columns": [float(np.median([r[k] for r in searched])) for k in ("best_residual_rows", "best_residual_columns")] if searched else None, "samples": rows, "method": "Integer full-valid-window mean-removed normalized correlation of log1p raw I^2+Q^2. Peak search relative to rounded common-ground prediction; no smoothing or complex interpolation.", "input_tiff_sha256": {str(b.path): b.hash for pair in sources.values() for b in pair}, "window_payload_bytes_read": sum(b.read_bytes for pair in sources.values() for b in pair), "evidence_sha256": {str(p): file_sha256(p) for p in (MAPPING, PLAN, IMPORT, Path(__file__), repo / "src/insar_monitor/amplitude_diagnostics.py")}, "limitations": ["Overlapping diagnostic patches are not independent samples; no acceptance threshold or accepted matches are inferred.", "These overlap model points are outside the exact requested pilot AOI; not a full AOI coverage check.", "Cross-date speckle, temporal changes and terrain/timing approximations can affect peaks; no complex phase or displacement is computed.", "Source hashes bind the four retained TIFFs; annotation support and nonzero signal are required for every candidate sample.", "Integer search within 12 pixels of model prediction only; boundary peaks and separated peak gaps must be examined before choosing any registration."]}
    output = repo / "work" / ("observed-amplitude-correspondence-"+uuid4().hex+".json")
    result["within_epoch_amplitude_overlap"] = within_epoch
    reverse_searches = [r["reverse_search"] for r in searched if r["reverse_search"] and "best_ncc" in r["reverse_search"]]
    result["reverse_searches"] = len(reverse_searches)
    result["reverse_peaks_returning_to_original_integer_centre"] = sum((r["best_residual_rows"], r["best_residual_columns"]) == (0, 0) for r in reverse_searches)
    common = [r for r in searched if r["predicted_centre_ncc"] is not None and r["same_index_control_ncc"] is not None]
    result["same_support_control_comparison"] = {"windows": len(common), "median_predicted_ncc": float(np.median([r["predicted_centre_ncc"] for r in common])) if common else None, "median_same_index_ncc": float(np.median([r["same_index_control_ncc"] for r in common])) if common else None}
    result["input_xml_sha256"] = {str(b.xml): b.xml_hash for pair in sources.values() for b in pair}
    result["window_payload_bytes_read"] = sum(b.read_bytes for pair in sources.values() for b in pair)
    result["point_scope"] = mapping.get("point_scope", "DIAGNOSTIC_OVERLAP_OUTSIDE_PILOT_AOI")
    result["secondary_date"] = args.secondary_date
    result["evidence_sha256"].pop(str(IMPORT), None)
    result["evidence_sha256"][str(args.input_evidence)] = file_sha256(args.input_evidence)
    result["evidence_sha256"].pop(str(MAPPING), None)
    result["evidence_sha256"][str(args.mapping)] = file_sha256(args.mapping)
    if aoi_controls:
        result["limitations"][1] = "Nine model-derived interior AOI locations only; patch centres inside requested AOI, not complete coverage or surveyed ground truth."
    result["limitations"][3] = "Source TIFF and parent XML hashes bind retained inputs. Every candidate sample must have valid annotation support; zero amplitude remains a valid observed value."
    atomic_json(output, result)
    print(json.dumps({"report": str(output), **{k:v for k,v in result.items() if k in ("searchable_windows", "boundary_peak_windows", "median_best_ncc", "median_predicted_ncc", "median_residual_rows_columns", "window_shape")}}))


if __name__ == "__main__":
    main()
