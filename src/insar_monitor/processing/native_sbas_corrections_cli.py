"""Offline, hash-bound correction builder for the bundled native SBAS CLI.

The JSON manifest points at actual local data. Arrays are never synthesized to
stand in for weather, split bands, baseline geometry, controls or ephemerides.
See docs/NATIVE_SBAS_CORRECTIONS_UK.md for the complete input contract.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import zipfile

import numpy as np

from . import native_sbas_corrections as c
from . import native_sbas_io as io

BUILD_SCHEMA = "insar-native-correction-build/1"
_METHODS = {"import-los-delay", "zenith", "ionosphere", "dem-error", "orbital-ramp", "tides"}


def _fail(code, message):
    raise c.CorrectionError(code, message)


def _json_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            _fail("CORRECTION_MANIFEST_INVALID", "duplicate manifest keys are not allowed")
        out[key] = value
    return out


def _path(root, value):
    if not isinstance(value, str) or not value:
        _fail("CORRECTION_MANIFEST_INVALID", "input paths must be nonempty strings")
    candidate = Path(value)
    return io._path(candidate if candidate.is_absolute() else root / candidate)


def _verified_file(root, value, expected, budget):
    path = _path(root, value)
    before = io._signature(path)
    if before[2] > budget:
        _fail("CORRECTION_INPUT_BYTE_LIMIT", "input file exceeds its declared byte budget")
    if c._file_hash(path) != c._hash(expected, "input SHA256"):
        _fail("CORRECTION_INPUT_HASH_MISMATCH", "input bytes do not match the predeclared manifest digest")
    if io._signature(path) != before:
        _fail("CORRECTION_INPUT_CHANGED", "input changed during checksum validation")
    return path, before


def _npz(path, max_bytes):
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > 32 or len({m.filename for m in members}) != len(members):
                _fail("CORRECTION_NPZ_INVALID", "NPZ must have at most 32 uniquely named arrays")
            if any("/" in m.filename or "\\" in m.filename or not m.filename.endswith(".npy")
                    or m.is_dir() or m.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    for m in members):
                _fail("CORRECTION_NPZ_INVALID", "NPZ must contain only plain local numeric array entries")
            if sum(m.file_size for m in members) > max_bytes:
                _fail("CORRECTION_NPZ_BYTE_LIMIT", "expanded NPZ arrays exceed the declared memory budget")
            for member in members:
                with archive.open(member) as stream:
                    version = np.lib.format.read_magic(stream)
                    if version == (1,0):
                        shape, _, dtype = np.lib.format.read_array_header_1_0(stream, max_header_size=65536)
                    elif version == (2,0):
                        shape, _, dtype = np.lib.format.read_array_header_2_0(stream, max_header_size=65536)
                    else:
                        _fail("CORRECTION_NPZ_INVALID", "unsupported numeric NPY header version")
                    logical = math.prod(shape) * dtype.itemsize
                    if (dtype.hasobject or dtype.kind not in "biufSU" or logical > max_bytes
                            or logical != member.file_size-stream.tell()):
                        _fail("CORRECTION_NPZ_BYTE_LIMIT", "NPY shape/type must fit the actual bounded member before allocation")
        with np.load(path, allow_pickle=False) as archive:
            arrays = {name: archive[name] for name in archive.files}
        if any(a.dtype.kind not in "biufSU" or a.dtype.hasobject for a in arrays.values()):
            _fail("CORRECTION_NPZ_INVALID", "only boolean, numeric and date-string arrays are supported")
        return arrays
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        if isinstance(exc, io.NativeSBASIOError):
            raise
        raise c.CorrectionError("CORRECTION_NPZ_INVALID", "cannot load a bounded non-pickle NPZ input") from exc


def _required(arrays, name):
    if name not in arrays:
        _fail("CORRECTION_INPUT_MISSING", f"required input array {name} is absent")
    return arrays[name]


def _aligned_dates(arrays, target, *, instants=False):
    labels = _required(arrays, "dates")
    if labels.ndim != 1 or labels.dtype.kind not in "SU":
        _fail("CORRECTION_EPOCH_MISMATCH", "dates must be a one-dimensional date-string array")
    parsed = io._dates(labels.tolist(), "UTC_INSTANT" if instants else target.time_basis, io.DEFAULT_MAX_INDEX)
    compared = tuple(x[:10] for x in parsed) if instants and target.time_basis == "UTC_DATE" else parsed
    if compared != target.dates:
        _fail("CORRECTION_EPOCH_MISMATCH", "input dates must match the target epochs in order, without interpolation")
    return parsed


def _raw_los_h5(path, target, crop, budget):
    h5py = io._h5py()
    with h5py.File(path, "r") as source:
        for name in ("date", "timeseries"):
            if not isinstance(source.get(name, getlink=True), h5py.HardLink):
                _fail("CORRECTION_H5_UNSAFE", "weather input must use local hard-link datasets")
        dates, field = source["date"], source["timeseries"]
        if (not isinstance(dates, h5py.Dataset) or not isinstance(field, h5py.Dataset)
                or dates.is_virtual or dates.external or field.is_virtual or field.external
                or dates.ndim != 1 or dates.dtype.kind != "S" or dates.dtype.itemsize > 40
                or field.ndim != 3 or field.dtype.kind != "f" or field.dtype.itemsize not in (4,8)):
            _fail("CORRECTION_H5_UNSAFE", "weather HDF5 must contain fixed-width dates and internal float epoch fields")
        if len(dates) != len(target.dates) or field.shape[0] != len(dates):
            _fail("CORRECTION_EPOCH_MISMATCH", "weather date and field counts must match the target")
        parsed = [x.decode("ascii") for x in dates[:]]
        parsed = [f"{x[:4]}-{x[4:6]}-{x[6:]}" if len(x) == 8 and x.isdigit() else x for x in parsed]
        if tuple(parsed) != target.dates:
            _fail("CORRECTION_EPOCH_MISMATCH", "weather dates must match the target epochs exactly")
        if source.attrs.get("UNIT") != "m" or any(key in source.attrs for key in ("REF_X","REF_Y","REF_DATE")):
            _fail("CORRECTION_H5_REFERENCE", "HDF5 import requires explicit metres and an absolute unreferenced delay product")
        if not isinstance(crop, list) or len(crop) != 4 or any(type(v) is not int for v in crop):
            _fail("CORRECTION_CROP_INVALID", "HDF5 import requires explicit [y0,y1,x0,x1] crop bounds")
        y0,y1,x0,x1 = crop
        if not 0 <= y0 < y1 <= field.shape[1] or not 0 <= x0 < x1 <= field.shape[2] or (y1-y0,x1-x0) != target.shape[1:]:
            _fail("CORRECTION_CROP_INVALID", "explicit weather crop must match the target spatial grid")
        if len(target.dates)*(y1-y0)*(x1-x0)*24 > budget:
            _fail("CORRECTION_INPUT_BYTE_LIMIT", "weather crop exceeds the declared working-memory budget")
        for ds in (dates, field):
            props = ds.id.get_create_plist()
            if any(props.get_filter(i)[0] not in (1,2,3,32000) for i in range(props.get_nfilters())):
                _fail("CORRECTION_H5_UNSAFE", "unsupported or lossy HDF5 filter")
            if ds.chunks is not None and np.prod(ds.chunks, dtype=object)*ds.dtype.itemsize > budget:
                _fail("CORRECTION_H5_CHUNK_LIMIT", "one decompressed weather chunk exceeds the memory budget")
        values = np.asarray(field[:,y0:y1,x0:x1], dtype=np.float64)
        if not np.isfinite(values).all():
            _fail("CORRECTION_H5_VALIDITY", "HDF5 source lacks an explicit mask and has nonfinite delay values")
        return values, np.ones(values.shape, dtype=bool)


def _target_data(target, ref, budget):
    m,h,w = target.shape
    if m*h*w*32 > budget:
        _fail("CORRECTION_WORKING_BYTE_LIMIT", "fitted correction builder exceeds its explicit working-memory budget")
    if not target.has_valid_mask and not target.has_components:
        _fail("CORRECTION_TARGET_MASK", "fitted correction requires an explicit target valid mask or connected components")
    anchor = target.read_window(ref[0],ref[0]+1,ref[1],ref[1]+1)
    anchor_valid = np.array(anchor["valid"][:,0,0], copy=True)
    if "components" in anchor:
        anchor_valid &= anchor["components"][:,0,0] > 0
    if not np.all(anchor_valid[target.keep]):
        _fail("CORRECTION_REFERENCE_INVALID", "reference must be valid in every retained observation")
    values = np.empty((m,h,w), dtype=float)
    valid = np.empty((m,h,w), dtype=bool)
    width = max(1,min(w, target.max_tile_bytes//max(m*128,1)))
    for y in range(h):
        for x in range(0,w,width):
            tile = target.read_window(y,y+1,x,min(w,x+width))
            use = np.array(tile["valid"], copy=True)
            use &= anchor_valid[:,None,None] & target.keep[:,None,None]
            if "components" in tile:
                use &= tile["components"] == anchor["components"]
            values[:,y:y+1,x:min(w,x+width)] = tile["displacement_m"] - anchor["displacement_m"]
            valid[:,y:y+1,x:min(w,x+width)] = use
    return values, valid


def _pixel_geometry(array, name, grid, n=None):
    a = c._array(array, name)
    allowed = [grid, ()] if n is None else [(n,), (n,*grid)]
    if a.shape not in allowed:
        _fail("CORRECTION_GEOMETRY_INVALID", f"{name} has an unsupported scalar/per-pixel shape")
    return a


def build_correction_from_manifest(manifest_path, output_path):
    """Build one explicit correction file and return a JSON-safe numerical receipt."""
    manifest_path = io._path(manifest_path)
    if manifest_path.stat().st_size > io.MAX_METADATA_BYTES:
        _fail("CORRECTION_MANIFEST_INVALID", "manifest exceeds 64 KiB")
    document = json.loads(manifest_path.read_text(encoding="utf-8"), object_pairs_hook=_json_pairs)
    document, _ = io._metadata(document)
    allowed_keys = {"schema","method","target_stack","target_stack_sha256","input_file","input_sha256",
        "grid_binding","model","effect_id","uncertainty","parameters","domain","input_format","kind",
        "los_positive","value_role","source_crop_yx","spatial_reference_pixel","temporal_reference_epoch",
        "max_working_bytes","max_input_bytes"}
    if set(document)-allowed_keys:
        _fail("CORRECTION_MANIFEST_INVALID", "manifest contains unsupported keys; no options are silently ignored")
    if document.get("schema") != BUILD_SCHEMA or not isinstance(document.get("method"),str) or document["method"] not in _METHODS:
        _fail("CORRECTION_MANIFEST_INVALID", "declare a supported build schema and method")
    method = document["method"]
    budget = io._positive_limit(document.get("max_working_bytes",256*1024**2), "max_working_bytes")
    max_input = io._positive_limit(document.get("max_input_bytes",1024**4), "max_input_bytes")
    root = manifest_path.parent
    target_path, target_signature = _verified_file(root, document.get("target_stack"), document.get("target_stack_sha256"), max_input)
    source_path, source_signature = _verified_file(root, document.get("input_file"), document.get("input_sha256"), max_input)
    if document.get("grid_binding") != "exact_target_grid":
        _fail("CORRECTION_GRID_DECLARATION", "declare input arrays/crop on the exact target grid; no implicit resampling occurs")
    model = io._text(document.get("model"), "model")
    effect_id = io._text(document.get("effect_id"), "effect_id")
    uncertainty = document.get("uncertainty")
    if not isinstance(uncertainty,str) or uncertainty not in c.UNCERTAINTIES:
        _fail("CORRECTION_MANIFEST_INVALID", "declare an explicit supported uncertainty scope")
    params = document.get("parameters", {})
    if not isinstance(params, dict):
        _fail("CORRECTION_MANIFEST_INVALID", "parameters must be a JSON object")
    allowed_params = {
        "import-los-delay":set(), "zenith":set(),
        "ionosphere":{"low_frequency_hz","high_frequency_hz","center_frequency_hz","max_amplification","phase_convention","ambiguity_status"},
        "dem-error":{"baseline_convention","max_condition"},
        "orbital-ramp":{"order","max_condition"}, "tides":{"tide_system"}}
    if set(params)-allowed_params[method]:
        _fail("CORRECTION_MANIFEST_INVALID", "method parameters contain unsupported keys")
    manifest_sha = c._file_hash(manifest_path)
    variance = None
    temporal_ref = document.get("temporal_reference_epoch")
    spatial_ref = document.get("spatial_reference_pixel")
    details = {}
    with io.StackReader(target_path, max_input_bytes=max_input, max_tile_bytes=budget) as target:
        domain = document.get("domain")
        input_format = document.get("input_format", "npz")
        arrays = {}
        if input_format == "mintpy_los_h5":
            if method != "import-los-delay" or domain != "epoch":
                _fail("CORRECTION_INPUT_FORMAT", "precomputed HDF5 delay supports epoch import only")
            values, valid = _raw_los_h5(source_path, target, document.get("source_crop_yx"), budget)
            if spatial_ref is not None or temporal_ref is not None:
                _fail("CORRECTION_H5_REFERENCE", "absolute HDF5 import cannot claim already applied referencing")
        elif input_format == "npz":
            arrays = _npz(source_path, budget//4)
            dates = _aligned_dates(arrays, target, instants=method=="tides")
        else:
            _fail("CORRECTION_INPUT_FORMAT", "input_format must be npz or mintpy_los_h5")
        if method == "import-los-delay":
            if document.get("los_positive") != "toward_satellite" or document.get("value_role") != "contamination_to_subtract":
                _fail("CORRECTION_SIGN_REQUIRED", "imported metre values need explicit toward-LOS contamination sign")
            kind = document.get("kind")
            if input_format == "npz":
                values, valid = _required(arrays,"values_m"), _required(arrays,"valid")
                variance = arrays.get("variance_m2")
        elif method == "zenith":
            kind = "troposphere"
            if domain != "epoch":
                _fail("CORRECTION_DOMAIN_REQUIRED", "zenith mapping requires absolute per-epoch delay fields")
            r = c.zenith_delay_to_los(_required(arrays,"zenith_delay_m"), _required(arrays,"incidence_rad"),
                valid=_required(arrays,"valid"), variance_m2=arrays.get("variance_m2"))
            values,valid,variance,details = r.values_m,r.valid,r.variance_m2,r.diagnostics
        elif method == "ionosphere":
            kind = "ionosphere"
            if domain != "ifgram":
                _fail("CORRECTION_DOMAIN_REQUIRED", "split-spectrum inputs must be actual unwrapped IFG subbands")
            if uncertainty != "estimated_from_observations":
                _fail("CORRECTION_UNCERTAINTY_CONFLICT", "split-band errors are derived from observations")
            r = c.split_spectrum_ionosphere(_required(arrays,"low_phase_rad"), _required(arrays,"high_phase_rad"),
                valid=_required(arrays,"valid"), phase_covariance_rad2=arrays.get("phase_covariance_rad2"), **params)
            values,valid,details = r.values_m,r.valid,r.diagnostics
            details["conditional_split_band_variance_available_in_source"] = r.variance_m2 is not None
        elif method in ("dem-error", "orbital-ramp"):
            if domain != "ifgram" or uncertainty != "estimated_from_observations" or temporal_ref is not None:
                _fail("CORRECTION_FIT_DOMAIN", "fitted nuisance fields require IFG domain and same-observation uncertainty")
            ref = c._pixel(spatial_ref, target.shape[1:])
            observations, valid = _target_data(target, ref, budget)
            values = np.full(target.shape, np.nan)
            details = {"fit_status_counts":{}, "reference_pixel":list(ref), "conditional_covariance_exported":False}
            if method == "dem-error":
                kind = "dem_error"
                baseline = _pixel_geometry(_required(arrays,"perpendicular_baseline_m"), "perpendicular_baseline_m", target.shape[1:], len(target.dates))
                distance = _pixel_geometry(_required(arrays,"slant_range_m"), "slant_range_m", target.shape[1:])
                incidence = _pixel_geometry(_required(arrays,"incidence_rad"), "incidence_rad", target.shape[1:])
                deformation = _required(arrays,"deformation_design")
                for y in range(target.shape[1]):
                    for x in range(target.shape[2]):
                        if (y,x) == ref:
                            values[:,y,x] = 0
                            continue
                        try:
                            fit = c.estimate_dem_error_ifgrams(observations[:,y,x], target.pairs,
                                baseline if baseline.ndim==1 else baseline[:,y,x],
                                float(distance if distance.ndim==0 else distance[y,x]),
                                float(incidence if incidence.ndim==0 else incidence[y,x]), deformation,
                                valid=valid[:,y,x], **params)
                            values[:,y,x] = fit.correction_m
                            status = "SOLVED"
                        except c.CorrectionError as exc:
                            if exc.code not in ("CORRECTION_FIT_UNDERDETERMINED","CORRECTION_FIT_RANK_DEFICIENT","CORRECTION_FIT_ILL_CONDITIONED"):
                                raise
                            valid[:,y,x] = False
                            status = exc.code
                        details["fit_status_counts"][status] = details["fit_status_counts"].get(status,0)+1
                if not details["fit_status_counts"].get("SOLVED",0):
                    _fail("CORRECTION_NO_SOLVED_TARGETS", "no non-reference DEM model was estimable; the anchor alone is not a correction result")
            else:
                kind = "orbital_ramp"
                for edge in range(target.shape[0]):
                    if not target.keep[edge]:
                        valid[edge] = False
                        continue
                    fit = c.estimate_orbital_ramp(observations[edge], _required(arrays,"x_m"),_required(arrays,"y_m"),
                        stable_mask=_required(arrays,"stable_mask"), stable_mask_source_sha256=document["input_sha256"],
                        reference_pixel=ref, valid=valid[edge], **params)
                    values[edge] = fit.correction_m
                    details["fit_status_counts"]["SOLVED"] = details["fit_status_counts"].get("SOLVED",0)+1
        elif method == "tides":
            kind = "solid_earth_tide"
            if domain != "epoch" or uncertainty != "unknown" or spatial_ref is not None or temporal_ref is not None:
                _fail("CORRECTION_TIDE_CONTRACT", "tidal predictions use unreferenced epoch fields and unknown total model error")
            r = c.solid_earth_tide_los(dates, _required(arrays,"longitude_deg"),_required(arrays,"latitude_deg"),
                _required(arrays,"height_m"),_required(arrays,"los_enu"),
                tt_minus_ut1_seconds=_required(arrays,"tt_minus_ut1_seconds"),time_source_sha256=document["input_sha256"],
                ut1_minus_utc_seconds=_required(arrays,"ut1_minus_utc_seconds"),
                sun_ecef_m=_required(arrays,"sun_ecef_m"),moon_ecef_m=_required(arrays,"moon_ecef_m"),
                ephemeris_source_sha256=document["input_sha256"],max_output_bytes=budget, **params)
            values,valid,details = r.values_m,r.valid,r.diagnostics
        if domain not in ("epoch","ifgram"):
            _fail("CORRECTION_DOMAIN_REQUIRED", "declare epoch or ifgram domain")
        if domain == "ifgram" and method not in ("dem-error","orbital-ramp"):
            if "pairs" not in arrays or not np.array_equal(arrays["pairs"],target.pairs):
                _fail("CORRECTION_PAIR_MISMATCH", "IFG input must explicitly contain the target pair array in order")
        required_shape = (len(target.dates) if domain=="epoch" else target.shape[0], *target.shape[1:])
        if np.shape(values) != required_shape or np.shape(valid) != required_shape:
            _fail("CORRECTION_SHAPE_INVALID", "built field and explicit valid mask must exactly match target support")
        if not np.any(valid):
            _fail("CORRECTION_NO_VALID_VALUES", "no valid correction samples were produced")
        provenance = dict(builder_schema=BUILD_SCHEMA, method=method, manifest_sha256=manifest_sha,
            input_sha256=document["input_sha256"], input_file_name=source_path.name,
            source_crop_yx=document.get("source_crop_yx"), numerical_diagnostics=details,
            scientific_validation=False, automatic_downloads=False)
        if (io._signature(target_path) != target_signature or io._signature(source_path) != source_signature
                or c._file_hash(manifest_path) != manifest_sha):
            _fail("CORRECTION_INPUT_CHANGED", "a manifest or verified input changed while building corrections")
        output = c.create_correction_stack(output_path, values, valid, dates=target.dates, domain=domain,
            pairs=target.pairs,target_stack_sha256=document["target_stack_sha256"],kind=kind,effect_id=effect_id,
            source_sha256=document["input_sha256"],model=model,
            grid_id=c.correction_grid_id(document["target_stack_sha256"],target.shape),uncertainty=uncertainty,
            time_basis=target.time_basis,variance_m2=variance,spatial_reference_pixel=spatial_ref,
            temporal_reference_epoch=temporal_ref,provenance=provenance,max_output_bytes=max_input)
    return dict(status="CORRECTION_FIELD_CREATED",output=str(output),sha256=c._file_hash(output),
                method=method,kind=kind,uncertainty=uncertainty,valid_samples=int(np.count_nonzero(valid)),
                diagnostics=details,scientific_validation=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build a correction from explicitly supplied local scientific inputs")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    try:
        result = build_correction_from_manifest(args.manifest,args.output)
    except (io.NativeSBASIOError,OSError,ValueError,TypeError) as exc:
        print(json.dumps({"status":"BLOCKED","reason_code":getattr(exc,"code","CORRECTION_BUILD_FAILED"),"message":str(exc)},ensure_ascii=False))
        return 2
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
