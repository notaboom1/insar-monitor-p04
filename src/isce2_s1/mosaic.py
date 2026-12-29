"""Common-geographic-grid burst/subswath mosaics with measured phase ties.

Each target pixel is mapped through reference orbit + ellipsoidal DEM to radar
coordinates. Complex samples are interpolated before taking their angle. Phase
ties are measured only on common support, and disconnected ties are explicit.
This is new geocoded mosaicking, not ISCE2's radar-grid VRT merge implementation.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
from pathlib import Path
import shutil

import numpy as np
from scipy.optimize import least_squares

from .errors import ProcessingError
from .geometry import RegularDEM, geo2rdr, llh_to_ecef
from .models import Burst
from .orbit import Orbit
from .runtime import (Deadline, assert_inputs_unchanged, check_cancelled, close_memmaps,
                      input_fingerprints, reserve_output, write_json)

_EXCLUSION_KEYS = ("shadowMask", "layoverMask", "visibilityUnknown")
_OPTIONAL_KEYS = (*_EXCLUSION_KEYS, "visibilityReason", "localIncidenceAngle", "atmospheric_phase")
_INPUT_KEYS = ("wrapped", "coherence", "valid", "bperp", *_OPTIONAL_KEYS, "amplitude_dispersion")


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _arrays_digest(arrays, *, cancelled=None):
    digest = hashlib.sha256()
    for array in arrays:
        digest.update(str(array.shape).encode())
        step = max(1, 65536 // max(1, int(np.prod(array.shape[1:]))))
        for start in range(0, len(array), step):
            check_cancelled(cancelled)
            digest.update(np.asarray(array[start:start + step], dtype="<f8").tobytes())
    return digest.hexdigest()


def _measurement_binding(layers, dem, grid, *, cancelled=None):
    return {"grid": asdict(grid), "reference_id": layers[0].reference_id,
        "dem_array_sha256": _arrays_digest((dem.latitudes, dem.longitudes, dem.heights), cancelled=cancelled),
        "layers": [{"id": layer.layer_id, "looks": list(layer.looks),
            "sensing_start": layer.burst.sensing_start, "azimuth_interval": layer.burst.azimuth_interval,
            "starting_range": layer.burst.starting_range, "range_pixel_spacing": layer.burst.range_pixel_spacing,
            "lines": layer.burst.lines, "samples": layer.burst.samples, "wavelength": layer.burst.wavelength,
            "terrain_visibility_applied": layer.metadata.get("terrain_visibility_applied", True),
            "orbit_array_sha256": _arrays_digest((layer.orbit.times, layer.orbit.positions, layer.orbit.velocities), cancelled=cancelled)}
            for layer in layers]}


def _overlap_selection(config):
    return {name: getattr(config, name) for name in
            ("minimum_coherence", "minimum_overlap_samples", "minimum_overlap_resultant")}


@dataclass(frozen=True)
class GeoGrid:
    """EPSG:4326 grid; west/north are the upper-left PIXEL CENTRE in degrees."""
    west: float
    north: float
    x_step: float
    y_step: float
    width: int
    height: int

    def validate(self):
        if any(type(v) is not int or v < 1 for v in (self.width, self.height)):
            raise ProcessingError("MOSAIC_GRID", "Grid width/height must be positive integers")
        if not np.isfinite([self.west, self.north, self.x_step, self.y_step]).all() or self.x_step <= 0 or self.y_step >= 0:
            raise ProcessingError("MOSAIC_GRID", "Use finite eastward x_step and southward y_step")
        east = self.west + (self.width - 1) * self.x_step
        south = self.north + (self.height - 1) * self.y_step
        if not -180 <= self.west <= east <= 180 or not -90 <= south <= self.north <= 90:
            raise ProcessingError("MOSAIC_GRID", "Grid must lie within geographic bounds without crossing the antimeridian")

    @property
    def shape(self):
        return self.height, self.width

    def coordinates(self, start, stop):
        return np.broadcast_arrays(self.north + np.arange(start, stop)[:, None] * self.y_step,
                                   self.west + np.arange(self.width)[None, :] * self.x_step)

    def metadata(self):
        return {"CRS": "EPSG:4326", "COORDINATE_SYSTEM": "geographic", "X_FIRST": self.west,
                "Y_FIRST": self.north, "X_STEP": self.x_step, "Y_STEP": self.y_step,
                "X_UNIT": "degrees", "Y_UNIT": "degrees", "PIXEL_COORDINATE_CONVENTION": "centre"}


@dataclass(frozen=True)
class MosaicConfig:
    tile_rows: int = 16
    memory_limit_mb: int = 1024
    max_output_pixels: int = 200_000_000
    minimum_coherence: float = .3
    minimum_overlap_samples: int = 64
    minimum_overlap_resultant: float = .9
    maximum_phase_fit_residual_rad: float = .25
    minimum_blend_resultant: float = .5
    require_connected: bool = True
    max_calibration_unknowns: int = 2048
    timeout_seconds: float | None = None

    def validate(self, grid=None):
        for name in ("tile_rows", "memory_limit_mb", "max_output_pixels", "minimum_overlap_samples", "max_calibration_unknowns"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ProcessingError("MOSAIC_CONFIG", name + " must be a positive integer")
        if self.memory_limit_mb < 64:
            raise ProcessingError("MOSAIC_CONFIG", "Mosaic memory budget must be at least 64 MiB")
        for name in ("minimum_coherence", "minimum_overlap_resultant", "minimum_blend_resultant"):
            if not math.isfinite(getattr(self, name)) or not 0 <= getattr(self, name) <= 1:
                raise ProcessingError("MOSAIC_CONFIG", name + " must be in [0,1]")
        if not math.isfinite(self.maximum_phase_fit_residual_rad) or not 0 < self.maximum_phase_fit_residual_rad < np.pi:
            raise ProcessingError("MOSAIC_CONFIG", "Phase fit tolerance must be in (0, pi)")
        if type(self.require_connected) is not bool:
            raise ProcessingError("MOSAIC_CONFIG", "require_connected must be Boolean")
        if self.timeout_seconds is not None and (not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0):
            raise ProcessingError("MOSAIC_CONFIG", "Timeout must be positive")
        if grid is not None:
            grid.validate()
            if grid.width * grid.height > self.max_output_pixels:
                raise ProcessingError("MOSAIC_RESOURCE_LIMIT", "Requested common grid exceeds max_output_pixels")


@dataclass(frozen=True)
class RadarLayer:
    layer_id: str
    burst: Burst
    orbit: Orbit
    looks: tuple[int, int]
    products: dict
    pair: tuple[str, str]
    reference_id: str
    metadata: dict = field(default_factory=dict)


def _row_count(config, grid, count):
    # Includes geodetic Newton temporaries, bilinear gathers, and cached layer
    # tiles used for overlap measurements. Source rasters remain mmap backed.
    safe = config.memory_limit_mb * 1024**2 // (grid.width * (768 + 96 * count))
    if safe < 1:
        raise ProcessingError("MOSAIC_RESOURCE_LIMIT", "One common-grid row exceeds the mosaic memory budget")
    return min(config.tile_rows, int(safe))


def _validate_layers(layers):
    if not isinstance(layers, (list, tuple)) or not layers or len(layers) > 256:
        raise ProcessingError("MOSAIC_LAYERS", "Supply one to 256 explicit radar layers")
    if any(not isinstance(layer, RadarLayer) for layer in layers):
        raise ProcessingError("MOSAIC_LAYERS", "Every layer must be a RadarLayer")
    if any(not isinstance(layer.burst, Burst) or not isinstance(layer.products, dict)
           or not isinstance(layer.metadata, dict) for layer in layers):
        raise ProcessingError("MOSAIC_LAYERS", "Each layer needs Burst geometry, a product mapping and JSON metadata")
    try:
        for layer in layers:
            _digest(layer.metadata)
    except (TypeError, ValueError) as exc:
        raise ProcessingError("MOSAIC_METADATA", "Layer metadata must contain finite JSON values") from exc
    ids = [layer.layer_id for layer in layers]
    if any(not isinstance(v, str) or not v for v in ids) or len(set(ids)) != len(ids):
        raise ProcessingError("MOSAIC_LAYERS", "Layer identifiers must be unique, nonempty strings")
    if any(not isinstance(layer.pair, (list, tuple)) or len(layer.pair) != 2
           or any(not isinstance(value, str) or not value for value in layer.pair)
           or layer.pair[0] == layer.pair[1]
           or not isinstance(layer.reference_id, str) or not layer.reference_id for layer in layers):
        raise ProcessingError("MOSAIC_IDENTITY", "Each layer needs two distinct acquisition identifiers and one reference identifier")
    if len({tuple(layer.pair) for layer in layers}) != 1 or len({layer.reference_id for layer in layers}) != 1:
        raise ProcessingError("MOSAIC_IDENTITY", "Layers must represent the same pair and reference acquisition")
    wavelength = layers[0].burst.wavelength
    for layer in layers:
        if (not isinstance(layer.looks, (list, tuple)) or len(layer.looks) != 2 or any(type(n) is not int or n < 1 for n in layer.looks)
                or not math.isclose(layer.burst.wavelength, wavelength, rel_tol=1e-8)):
            raise ProcessingError("MOSAIC_IDENTITY", "Invalid look factors or inconsistent radar wavelengths")
        burst = layer.burst
        if (not isinstance(layer.orbit, Orbit) or type(burst.lines) is not int or type(burst.samples) is not int
                or min(burst.lines, burst.samples) < 2 or not np.isfinite(burst.sensing_start)
                or not np.isfinite([burst.azimuth_interval, burst.starting_range, burst.range_pixel_spacing, burst.wavelength]).all()
                or min(burst.azimuth_interval, burst.starting_range, burst.range_pixel_spacing, burst.wavelength) <= 0):
            raise ProcessingError("MOSAIC_GEOMETRY", "Layers need finite positive range/timing geometry and a real orbit")


@contextmanager
def _open_layers(layers):
    opened = []
    try:
        for layer in layers:
            arrays = {}
            opened.append(arrays)
            for key in _INPUT_KEYS:
                if key not in layer.products:
                    if key in {"wrapped", "coherence", "valid", "bperp"}:
                        raise ProcessingError("MOSAIC_PRODUCT", f"Layer {layer.layer_id} lacks {key}")
                    continue
                path = Path(layer.products[key])
                if path.suffix.lower() != ".npy":
                    raise ProcessingError("MOSAIC_PRODUCT", "Mosaic inputs must be mmap-compatible NPY rasters")
                try:
                    arrays[key] = np.load(path, mmap_mode="r", allow_pickle=False)
                except (OSError, ValueError, TypeError) as exc:
                    raise ProcessingError("MOSAIC_PRODUCT", f"Cannot read {layer.layer_id}/{key} as a numeric NPY raster") from exc
            shape = (layer.burst.lines // layer.looks[0], layer.burst.samples // layer.looks[1])
            if min(shape) < 2 or any(a.shape != shape for a in arrays.values()) or not np.iscomplexobj(arrays["wrapped"]):
                raise ProcessingError("MOSAIC_PRODUCT", "Product shapes must match the declared looked radar grid")
            if any(arrays[name].dtype.kind not in "bui" for name in arrays if name in {"valid", "visibilityReason", *_EXCLUSION_KEYS}):
                raise ProcessingError("MOSAIC_PRODUCT", "Validity and exclusion rasters must have integer or Boolean samples")
            if any(arrays[name].dtype.kind not in "fiu" for name in ("coherence", "bperp")):
                raise ProcessingError("MOSAIC_PRODUCT", "Coherence and baseline must have real numeric samples")
        yield opened
    finally:
        for arrays in opened:
            close_memmaps(arrays)


def _bilinear(values, rows, cols, support, *, angle=False, bitwise=False):
    """Masked pixel-centre interpolation; all nonzero-weight corners must exist."""
    nrow, ncol = values.shape
    valid = np.isfinite(rows) & np.isfinite(cols) & (rows >= -1e-7) & (cols >= -1e-7)
    valid &= (rows <= nrow - 1 + 1e-7) & (cols <= ncol - 1 + 1e-7)
    r = np.clip(np.where(valid, rows, 0.), 0, nrow - 1)
    c = np.clip(np.where(valid, cols, 0.), 0, ncol - 1)
    i, j = np.floor(r).astype(np.int64), np.floor(c).astype(np.int64)
    i1, j1 = np.minimum(i + 1, nrow - 1), np.minimum(j + 1, ncol - 1)
    dy, dx = r - i, c - j
    dtype = np.uint16 if bitwise else np.complex128 if angle or np.iscomplexobj(values) else np.float64
    output = np.zeros(rows.shape, dtype=dtype)
    for y, x, weight in ((i, j, (1 - dy) * (1 - dx)), (i1, j, dy * (1 - dx)),
                         (i, j1, (1 - dy) * dx), (i1, j1, dy * dx)):
        sample = np.asarray(values[y, x])
        used = weight > 1e-12
        good = np.isfinite(sample)
        if support is not None:
            good &= np.asarray(support[y, x], bool)
        valid &= ~used | good
        value = np.exp(1j * np.deg2rad(sample)) if angle else sample
        if bitwise:
            output |= np.where(good & used, sample, 0).astype(np.uint16)
        else:
            output += weight * np.where(good, value, 0.)
    if angle:
        output = np.rad2deg(np.angle(output))
    return output, valid


def sample_layer(layer, arrays, latitudes, longitudes, heights, *, cancelled=None):
    """Map a geographic tile into one looked reference radar burst."""
    check_cancelled(cancelled)
    xyz = llh_to_ecef(latitudes, longitudes, heights)
    b = layer.burst
    times, ranges, geometric = geo2rdr(layer.orbit, xyz, initial_time=b.sensing_mid,
                                      time_bounds=(b.sensing_start, b.sensing_stop), cancelled=cancelled)
    # Zero Doppler + range alone has two look-side solutions. Sentinel-1 is
    # right-looking; never mirror the radar scene across the satellite track.
    side = np.zeros(geometric.shape, bool)
    positions, velocities = layer.orbit.interpolate(times[geometric])
    side[geometric] = np.sum((xyz[geometric] - positions) * np.cross(velocities, positions), axis=-1) > 0
    geometric &= side
    rows = ((times - b.sensing_start) / b.azimuth_interval - (layer.looks[0] - 1) / 2) / layer.looks[0]
    cols = ((ranges - b.starting_range) / b.range_pixel_spacing - (layer.looks[1] - 1) / 2) / layer.looks[1]
    valid = geometric & np.isfinite(heights)
    signal, good = _bilinear(arrays["wrapped"], rows, cols, arrays["valid"])
    valid &= good & (np.abs(signal) > 0)
    coherence, good = _bilinear(arrays["coherence"], rows, cols, arrays["valid"])
    valid &= good & (coherence >= 0) & (coherence <= 1)
    baseline, good = _bilinear(arrays["bperp"], rows, cols, arrays["valid"])
    valid &= good
    excluded = {}
    enforced = np.zeros(valid.shape, bool)
    diagnostic_coverage = np.zeros(valid.shape, bool)
    for name in _EXCLUSION_KEYS:
        if name in arrays:
            # Reuse the finite corner support of the exclusion array. Positive
            # interpolated values mean ANY weighted corner excludes the pixel.
            mask, known = _bilinear(arrays[name], rows, cols, None)
            excluded[name] = geometric & known & (mask > 1e-12)
            diagnostic_coverage |= geometric & known
            if name != "visibilityUnknown" or layer.metadata.get("terrain_visibility_applied", True):
                enforced |= excluded[name]
    valid &= ~enforced
    extras = {}
    if "visibilityReason" in arrays:
        reason, known = _bilinear(arrays["visibilityReason"], rows, cols, None, bitwise=True)
        extras["visibilityReason"] = np.where(geometric & known, reason, 0).astype(np.uint16)
    for name in ("localIncidenceAngle", "atmospheric_phase"):
        if name in arrays:
            value, good = _bilinear(arrays[name], rows, cols, arrays["valid"])
            extras[name] = np.where(valid & good, value, np.nan)
    if "amplitude_dispersion" in arrays:
        value, good = _bilinear(arrays["amplitude_dispersion"], rows, cols,
                                np.isfinite(arrays["amplitude_dispersion"]))
        extras["amplitude_dispersion"] = np.where(geometric & good, value, np.nan)
    return {"wrapped": signal, "coherence": coherence, "valid": valid,
            "bperp": baseline, "terrain_excluded": enforced,
            "visibility_coverage": diagnostic_coverage, **excluded, **extras}


def common_geometry(orbit, latitudes, longitudes, heights, *, time_bounds, cancelled=None):
    check_cancelled(cancelled)
    xyz = llh_to_ecef(latitudes, longitudes, heights)
    times, slant_range, valid = geo2rdr(orbit, xyz, time_bounds=time_bounds, cancelled=cancelled)
    positions = np.full(xyz.shape, np.nan)
    positions[valid], velocities = orbit.interpolate(times[valid])
    side = np.zeros(valid.shape, bool)
    side[valid] = np.sum((xyz[valid] - positions[valid]) * np.cross(velocities, positions[valid]), axis=-1) > 0
    valid &= side
    delta = positions - xyz
    with np.errstate(invalid="ignore", divide="ignore"):
        look = delta / np.linalg.norm(delta, axis=-1)[..., None]
    lat, lon = np.deg2rad(latitudes), np.deg2rad(longitudes)
    normal = np.stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)), axis=-1)
    east = np.stack((-np.sin(lon), np.cos(lon), np.zeros(lon.shape)), axis=-1)
    north = np.stack((-np.sin(lat) * np.cos(lon), -np.sin(lat) * np.sin(lon), np.cos(lat)), axis=-1)
    dot = np.sum(look * normal, axis=-1)
    incidence = np.rad2deg(np.arccos(np.clip(dot, -1, 1)))
    azimuth = np.rad2deg(np.arctan2(-np.sum(look * east, axis=-1), np.sum(look * north, axis=-1)))
    valid &= np.isfinite(heights) & (dot > 0)
    return {"latitude": latitudes, "longitude": longitudes, "height": heights, "ecef": xyz,
            "slantRangeDistance": np.where(valid, slant_range, np.nan),
            "incidenceAngle": np.where(valid, incidence, np.nan),
            "azimuthAngle": np.where(valid, azimuth, np.nan)}, valid


def measure_overlaps(layers, dem, grid, config=None, *, cancelled=None, progress=None):
    """Stream phase observations from actual common geographic support."""
    config = MosaicConfig() if config is None else config
    config.validate(grid)
    _validate_layers(layers)
    if not isinstance(dem, RegularDEM):
        raise ProcessingError("MOSAIC_DEM", "Supply a regular ellipsoidal DEM")
    cancelled = Deadline(cancelled, config.timeout_seconds)
    inputs = input_fingerprints([value for layer in layers for key, value in layer.products.items() if key in _INPUT_KEYS], cancelled=cancelled)
    binding = _measurement_binding(layers, dem, grid, cancelled=cancelled)
    accumulator, coverage = {}, {layer.layer_id: 0 for layer in layers}
    tile = _row_count(config, grid, len(layers))
    with _open_layers(layers) as opened:
        for start in range(0, grid.height, tile):
            check_cancelled(cancelled)
            stop = min(grid.height, start + tile)
            lat, lon = grid.coordinates(start, stop)
            heights = dem.sample(lat, lon)
            samples = [sample_layer(layer, arrays, lat, lon, heights, cancelled=cancelled)
                       for layer, arrays in zip(layers, opened)]
            for layer, sample in zip(layers, samples):
                coverage[layer.layer_id] += int(np.count_nonzero(sample["valid"]))
            for i in range(len(layers)):
                a = samples[i]
                if not a["valid"].any():
                    continue
                for j in range(i + 1, len(layers)):
                    b = samples[j]
                    valid = a["valid"] & b["valid"] & (a["coherence"] >= config.minimum_coherence) & (b["coherence"] >= config.minimum_coherence)
                    if not valid.any():
                        continue
                    difference = a["wrapped"][valid] * np.conj(b["wrapped"][valid])
                    phasors = difference / np.abs(difference)
                    weight = a["coherence"][valid] * b["coherence"][valid]
                    item = accumulator.setdefault((i, j), [0, 0., 0., 0j])
                    item[0] += len(weight)
                    item[1] += float(weight.sum())
                    item[2] += float(np.sum(weight**2))
                    item[3] += np.sum(weight * phasors)
            if progress:
                progress({"stage": "mosaic_overlap", "completed_rows": stop, "total_rows": grid.height})
    observations = []
    for (i, j), (count, weight, weight2, vector) in sorted(accumulator.items()):
        resultant = float(np.clip(abs(vector) / weight, 0., 1.)) if weight > 0 else 0.
        effective = weight * weight / weight2 if weight2 > 0 else 0.
        sigma = math.sqrt(max(0., 1 - resultant**2) / max(1e-20, 2 * effective * resultant**2))
        accepted = count >= config.minimum_overlap_samples and resultant >= config.minimum_overlap_resultant and effective > 0
        observations.append({"first": layers[i].layer_id, "second": layers[j].layer_id,
            "pair": list(layers[i].pair), "samples": count, "effective_samples": effective,
            "phase_difference_rad": float(np.angle(vector)), "resultant": resultant,
            "formal_sigma_rad": sigma, "accepted": bool(accepted),
            "reason": "ACCEPTED" if accepted else "INSUFFICIENT_OR_INCONSISTENT_PHASE_OVERLAP"})
    assert_inputs_unchanged(inputs)
    return {"pair": list(layers[0].pair), "coverage_pixels": coverage, "inputs": inputs,
            "binding": binding, "selection": _overlap_selection(config),
            "observations": observations,
            "uncertainty_scope": "Formal weighted independent-sample circular uncertainty; spatial correlation and geolocation/systematic errors are not included"}


def _components(ids, observations):
    graph = {key: set() for key in ids}
    for item in observations:
        if item["accepted"]:
            graph[item["first"]].add(item["second"])
            graph[item["second"]].add(item["first"])
    components = []
    unseen = set(ids)
    while unseen:
        found = {min(unseen)}
        pending = list(found)
        while pending:
            here = pending.pop()
            new = graph[here] - found
            found |= new
            pending.extend(new)
        unseen -= found
        components.append(sorted(found))
    return components


def _matrix_budget(rows, columns, config):
    if columns > config.max_calibration_unknowns or 8 * (rows * columns * 6 + columns * columns * 8) > config.memory_limit_mb * 1024**2:
        raise ProcessingError("MOSAIC_CALIBRATION_LIMIT", "Phase calibration exceeds its explicit matrix budget")


def _fit(design, phases, weights, config, *, initial=None, cancelled=None):
    design = np.asarray(design, dtype=np.float64)
    phases = np.asarray(phases, dtype=np.float64)
    weights = np.asarray(weights, dtype=np.float64)
    n = design.shape[1]
    _matrix_budget(design.shape[0], n, config)
    check_cancelled(cancelled)
    rank = int(np.linalg.matrix_rank(design)) if design.size else 0
    if rank != n:
        raise ProcessingError("MOSAIC_PHASE_UNOBSERVABLE", "Overlap measurements cannot determine every requested relative phase gauge")
    scaled = np.sqrt(weights / max(weights.max(), 1.))
    linear = np.linalg.lstsq(design * scaled[:, None], phases * scaled, rcond=None)[0]
    def residual(value):
        check_cancelled(cancelled)
        difference = design @ value - phases
        return np.concatenate((scaled * np.sin(difference), scaled * (1 - np.cos(difference))))
    def jacobian(value):
        check_cancelled(cancelled)
        difference = design @ value - phases
        return np.concatenate(((scaled * np.cos(difference))[:, None] * design,
                               (scaled * np.sin(difference))[:, None] * design), axis=0)
    best = None
    for guess in ((initial, linear, np.zeros(n)) if initial is not None else (linear, np.zeros(n))):
        result = least_squares(residual, guess, jac=jacobian, max_nfev=100, ftol=1e-10, xtol=1e-10, gtol=1e-10)
        if best is None or np.linalg.norm(result.fun) < np.linalg.norm(best.fun):
            best = result
    errors = np.angle(np.exp(1j * (design @ best.x - phases)))
    if not best.success or not np.isfinite(best.x).all() or np.max(np.abs(errors), initial=0.) > config.maximum_phase_fit_residual_rad:
        raise ProcessingError("MOSAIC_PHASE_INCONSISTENT", "Measured phase ties are inconsistent with a constant-offset model")
    covariance = np.linalg.inv(design.T @ (weights[:, None] * design))
    return best.x, errors, np.sqrt(np.maximum(0, np.diag(covariance)))


def solve_phase_offsets(measurement, config=None, *, cancelled=None):
    config = MosaicConfig() if config is None else config
    config.validate()
    ids = sorted(key for key, count in measurement["coverage_pixels"].items() if count > 0)
    if not ids:
        raise ProcessingError("MOSAIC_EMPTY", "No supplied burst covers the requested common grid")
    observations = [o for o in measurement["observations"] if o["accepted"]]
    components = _components(ids, observations)
    if config.require_connected and len(components) > 1:
        raise ProcessingError("MOSAIC_PHASE_DISCONNECTED", "No measured phase connection between layer groups: " + repr(components))
    offsets, uncertainty, groups, residuals = {}, {}, {}, []
    for group, members in enumerate(components, 1):
        anchor = members[0]
        offsets[anchor] = 0.
        uncertainty[anchor] = 0.
        groups.update({name: group for name in members})
        if len(members) == 1:
            continue
        columns = {name: i for i, name in enumerate(members[1:])}
        local = [o for o in observations if o["first"] in members and o["second"] in members]
        _matrix_budget(len(local), len(columns), config)
        design = np.zeros((len(local), len(columns)))
        for row, item in enumerate(local):
            if item["first"] in columns:
                design[row, columns[item["first"]]] = 1
            if item["second"] in columns:
                design[row, columns[item["second"]]] = -1
        # A spanning-tree seed avoids interpreting principal circular angles as
        # inconsistent real-valued equations when the graph crosses +/- pi.
        seeded = {anchor: 0.}
        pending = [anchor]
        while pending:
            name = pending.pop()
            for item in local:
                if item["first"] == name and item["second"] not in seeded:
                    seeded[item["second"]] = seeded[name] - item["phase_difference_rad"]
                    pending.append(item["second"])
                elif item["second"] == name and item["first"] not in seeded:
                    seeded[item["first"]] = seeded[name] + item["phase_difference_rad"]
                    pending.append(item["first"])
        solution, errors, sigma = _fit(design, [o["phase_difference_rad"] for o in local],
            [1 / max(o["formal_sigma_rad"]**2, 1e-8) for o in local], config,
            initial=np.array([seeded[name] for name in columns]), cancelled=cancelled)
        for name, col in columns.items():
            offsets[name] = float(np.angle(np.exp(1j * solution[col])))
            uncertainty[name] = float(sigma[col])
        residuals.extend({"first": o["first"], "second": o["second"], "residual_rad": float(error)} for o, error in zip(local, errors))
    return {"method": "measured_constant_phase_overlap_synchronization", "offsets_rad": offsets,
            "measurement_digest": _digest(measurement),
            "formal_sigma_rad": uncertainty, "components": components, "layer_component": groups,
            "global_phase_connected": len(components) == 1, "residuals": residuals,
            "phase_correction": "multiply each layer by exp(-i * offset)",
            "gauge": "First layer in each measured component is zero by definition; relative gauges between components are unknown"}


def solve_stack_phase_offsets(measurements, dates, config=None, *, cancelled=None):
    """Fit epoch-by-layer gauges jointly, retaining temporal phase closure."""
    config = MosaicConfig() if config is None else config
    config.validate()
    dates = tuple(dates)
    if len(dates) < 2 or dates != tuple(sorted(set(dates))):
        raise ProcessingError("MOSAIC_DATES", "Supply unique chronological dates")
    ids = sorted({key for m in measurements for key, count in m["coverage_pixels"].items() if count > 0})
    observations = [o for m in measurements for o in m["observations"] if o["accepted"]]
    components = _components(ids, observations)
    if not ids or (config.require_connected and len(components) > 1):
        raise ProcessingError("MOSAIC_PHASE_DISCONNECTED", "The stack lacks a connected spatial phase overlap network")
    epoch_offsets = {date: {} for date in dates}
    groups, sigma_record, residuals = {}, {}, []
    for group, members in enumerate(components, 1):
        anchor = members[0]
        groups.update({name: group for name in members})
        for date in dates:
            epoch_offsets[date].update({name: 0. for name in members})
        if len(members) == 1:
            continue
        local = [o for o in observations if o["first"] in members and o["second"] in members]
        _matrix_budget(len(local), (len(dates) - 1) * (len(members) - 1), config)
        variables = [(date, name) for date in dates[1:] for name in members[1:]]
        columns = {key: i for i, key in enumerate(variables)}
        design = np.zeros((len(local), len(variables)))
        for row, item in enumerate(local):
            first_date, second_date = item["pair"]
            if first_date not in dates or second_date not in dates or first_date >= second_date:
                raise ProcessingError("MOSAIC_DATES", "Overlap observations must identify chronological known pairs")
            for key, coefficient in (((first_date, item["first"]), 1.), ((second_date, item["first"]), -1.),
                                     ((first_date, item["second"]), -1.), ((second_date, item["second"]), 1.)):
                if key in columns:
                    design[row, columns[key]] += coefficient
        solution, errors, sigma = _fit(design, [o["phase_difference_rad"] for o in local],
            [1 / max(o["formal_sigma_rad"]**2, 1e-8) for o in local], config, cancelled=cancelled)
        for (date, name), col in columns.items():
            epoch_offsets[date][name] = float(solution[col])
            sigma_record[date + ":" + name] = float(sigma[col])
        residuals.extend({"pair": o["pair"], "first": o["first"], "second": o["second"], "residual_rad": float(error)} for o, error in zip(local, errors))
    pair_calibrations = {}
    for measurement in measurements:
        first, second = measurement["pair"]
        offsets = {name: float(np.angle(np.exp(1j * (epoch_offsets[first][name] - epoch_offsets[second][name])))) for name in ids}
        pair_calibrations[first + "_" + second] = {"offsets_rad": offsets, "layer_component": groups,
            "measurement_digest": _digest(measurement),
            "components": components, "global_phase_connected": len(components) == 1,
            "method": "joint_epoch_layer_phase_calibration", "phase_correction": "multiply by exp(-i * offset)"}
    return {"method": "joint_epoch_layer_phase_calibration", "epoch_offsets_rad": epoch_offsets,
            "formal_sigma_rad": sigma_record, "components": components, "layer_component": groups,
            "global_phase_connected": len(components) == 1, "residuals": residuals,
            "pair_calibrations": pair_calibrations,
            "temporal_gauge": "First epoch of every layer and all epochs of each spatial anchor layer are fixed to zero; pair corrections are epoch differences"}


def mosaic_pair(layers, dem, grid, output_directory, *, config=None, calibration=None,
                measurement=None, cancelled=None, progress=None, report_iw=False):
    """Create one common-grid wrapped scene; never merge unwrapped phase arrays."""
    config = MosaicConfig() if config is None else config
    config.validate(grid)
    _validate_layers(layers)
    if not isinstance(dem, RegularDEM):
        raise ProcessingError("MOSAIC_DEM", "Supply a regular ellipsoidal DEM")
    deadline = Deadline(cancelled, config.timeout_seconds)
    paths = [Path(value) for layer in layers for key, value in layer.products.items() if key in _INPUT_KEYS]
    root = reserve_output(output_directory, paths)
    record = {"schema_version": "1.0", "kind": "COMMON_GEOGRAPHIC_WRAPPED_MOSAIC", "status": "IN_PROGRESS",
              "grid": asdict(grid), "grid_metadata": grid.metadata(), "pair": list(layers[0].pair),
              "reference_id": layers[0].reference_id, "config": asdict(config),
              "scientific_acceptance": False, "scientific_readiness": "NOT_VALIDATED",
              "layers": [{"layer_id": layer.layer_id, "metadata": layer.metadata} for layer in layers]}
    output = {}
    try:
        write_json(root / "manifest.json", record)
        has_amplitude_dispersion = any("amplitude_dispersion" in layer.products for layer in layers)
        output_bytes_per_pixel = 112 + (4 if has_amplitude_dispersion else 0)
        if shutil.disk_usage(root).free < grid.width * grid.height * output_bytes_per_pixel + 64 * 1024**2:
            raise ProcessingError("MOSAIC_DISK_BUDGET", "Insufficient disk for common-grid products")
        record["inputs"] = input_fingerprints(paths, cancelled=deadline)
        if measurement is None:
            measurement = measure_overlaps(layers, dem, grid, config, cancelled=deadline, progress=progress)
        if (measurement.get("inputs") != record["inputs"]
                or measurement.get("selection") != _overlap_selection(config)
                or measurement.get("binding") != _measurement_binding(layers, dem, grid, cancelled=deadline)):
            raise ProcessingError("MOSAIC_MEASUREMENT_BINDING", "Phase observations must match these unchanged source rasters, DEM, grid and radar geometry")
        record["overlap"] = measurement
        write_json(root / "manifest.json", record)
        if calibration is None:
            calibration = solve_phase_offsets(measurement, config, cancelled=deadline)
        active = {key for key, count in measurement["coverage_pixels"].items() if count > 0}
        if not active.issubset(calibration.get("offsets_rad", {})) or not active.issubset(calibration.get("layer_component", {})):
            raise ProcessingError("MOSAIC_CALIBRATION", "Every covering layer needs a measured component and phase offset")
        if config.require_connected and not calibration.get("global_phase_connected"):
            raise ProcessingError("MOSAIC_PHASE_DISCONNECTED", "Global phase continuity is required by configuration")
        if (measurement.get("pair") != list(layers[0].pair)
                or calibration.get("measurement_digest") != _digest(measurement)
                or set(measurement["coverage_pixels"]) != {layer.layer_id for layer in layers}
                or any(not math.isfinite(calibration["offsets_rad"][name]) for name in active)
                or any(type(calibration["layer_component"][name]) is not int or calibration["layer_component"][name] < 1 for name in active)):
            raise ProcessingError("MOSAIC_CALIBRATION", "Phase ties must identify this exact pair and its finite layer gauges")
        record["calibration"] = calibration
        specs = [("wrapped", "<c8"), ("coherence", "<f4"), ("valid", "|u1"), ("bperp", "<f4"),
                 ("source_count", "<u2"), ("phase_component", "<u4"), ("blend_resultant", "<f4"),
                 ("latitude", "<f8"), ("longitude", "<f8"), ("height", "<f4"),
                 ("incidenceAngle", "<f4"), ("azimuthAngle", "<f4"),
                 ("slantRangeDistance", "<f8"), ("ecef", "<f8")]
        exclusion_names = sorted({key for layer in layers for key in layer.products if key in _EXCLUSION_KEYS})
        extra_names = sorted({key for layer in layers for key in layer.products if key in {"visibilityReason", "localIncidenceAngle", "atmospheric_phase", "amplitude_dispersion"}})
        specs += [(key, "|u1") for key in exclusion_names]
        specs += [(key, "<u2" if key == "visibilityReason" else "<f4") for key in extra_names]
        for name, dtype in specs:
            output[name] = np.lib.format.open_memmap(root / (name + ".npy"), mode="w+", dtype=dtype,
                                                    shape=(*grid.shape, 3) if name == "ecef" else grid.shape)
        tile = _row_count(config, grid, len(layers))
        scene_time_bounds = (min(layer.burst.sensing_start for layer in layers),
                             max(layer.burst.sensing_stop for layer in layers))
        total_valid = 0
        if report_iw:
            # Diagnostic counters only. Multiple bursts in the same IW share
            # one bit, so an intra-IW overlap cannot count as a second swath.
            iw_bits = {"IW1": 1, "IW2": 2, "IW3": 4}
            layer_iw = {layer.layer_id: layer.layer_id.split(":", 1)[0] for layer in layers}
            if not set(layer_iw.values()) <= set(iw_bits):
                raise ProcessingError("MOSAIC_LAYER_SUPPORT", "Expected Sentinel-1 IW layer identifiers")
            contributions = {iw: 0 for iw in sorted(set(layer_iw.values()))}
            overlap_cells = 0
        with _open_layers(layers) as opened:
            for start in range(0, grid.height, tile):
                check_cancelled(deadline)
                stop = min(grid.height, start + tile)
                lat, lon = grid.coordinates(start, stop)
                height = dem.sample(lat, lon)
                geometry, geo_valid = common_geometry(
                    layers[0].orbit, lat, lon, height, time_bounds=scene_time_bounds,
                    cancelled=deadline)
                shape = lat.shape
                total = np.zeros(shape, np.complex128)
                phasors = np.zeros(shape, np.complex128)
                weights, coherence, baseline = (np.zeros(shape) for _ in range(3))
                count = np.zeros(shape, np.uint16)
                if report_iw:
                    contributors = np.zeros(shape, np.uint8)
                component = np.zeros(shape, np.uint32)
                disagreement = np.zeros(shape, bool)
                excluded = {key: np.zeros(shape, bool) for key in exclusion_names}
                enforced = np.zeros(shape, bool)
                diagnostic_coverage = np.zeros(shape, bool)
                reason = np.zeros(shape, np.uint16)
                extras = {key: np.zeros(shape) for key in extra_names if key != "visibilityReason"}
                extra_weights = {key: np.zeros(shape) for key in extras}
                for layer, arrays in zip(layers, opened):
                    sample = sample_layer(layer, arrays, lat, lon, height, cancelled=deadline)
                    good = sample["valid"] & geo_valid
                    for key in excluded:
                        if key in sample:
                            excluded[key] |= sample[key]
                    enforced |= sample["terrain_excluded"]
                    diagnostic_coverage |= sample["visibility_coverage"]
                    if "visibilityReason" in sample:
                        reason |= sample["visibilityReason"]
                    if layer.layer_id not in active:
                        continue
                    weight = np.where(good, np.maximum(sample["coherence"], 1e-6)**2, 0.)
                    group = calibration["layer_component"][layer.layer_id]
                    disagreement |= good & (component != 0) & (component != group)
                    component = np.where(good & (component == 0), group, component)
                    corrected = sample["wrapped"] * np.exp(-1j * calibration["offsets_rad"][layer.layer_id])
                    total += weight * np.where(good, corrected, 0.)
                    phasors += weight * np.where(good, corrected / np.maximum(np.abs(corrected), 1e-30), 0.)
                    weights += weight
                    coherence += weight * np.where(good, sample["coherence"], 0.)
                    baseline += weight * np.where(good, sample["bperp"], 0.)
                    for key in extras:
                        if key in sample:
                            present = good & np.isfinite(sample[key])
                            extras[key] += weight * np.where(present, sample[key], 0.)
                            extra_weights[key] += weight * present
                    count += good
                    if report_iw:
                        contributors[good] |= iw_bits[layer_iw[layer.layer_id]]
                denominator = np.maximum(weights, 1e-30)
                resultant = np.abs(phasors) / denominator
                valid = (weights > 0) & ~disagreement & ~enforced & (resultant >= config.minimum_blend_resultant)
                valid &= np.isfinite(total) & (np.abs(total) > 0)
                sl = slice(start, stop)
                output["wrapped"][sl] = np.where(valid, total / denominator, 0)
                output["coherence"][sl] = np.where(valid, coherence / denominator, np.nan)
                output["bperp"][sl] = np.where(valid, baseline / denominator, np.nan)
                output["valid"][sl] = valid
                output["source_count"][sl] = np.where(valid, count, 0)
                output["phase_component"][sl] = np.where(valid, component, 0)
                output["blend_resultant"][sl] = np.where(weights > 0, resultant, np.nan)
                for key, values in geometry.items():
                    output[key][sl] = np.where(geo_valid[..., None] if key == "ecef" else geo_valid, values, np.nan)
                for key, values in excluded.items():
                    if key == "visibilityUnknown":
                        values |= ~diagnostic_coverage
                    output[key][sl] = values
                if "visibilityReason" in output:
                    output["visibilityReason"][sl] = reason
                for key, values in extras.items():
                    output[key][sl] = np.where(valid & (extra_weights[key] > 0), values / np.maximum(extra_weights[key], 1e-30), np.nan)
                if report_iw:
                    contributors[~valid] = 0
                    for iw in contributions:
                        contributions[iw] += int(np.count_nonzero(contributors & iw_bits[iw]))
                    overlap_cells += int(np.count_nonzero((contributors == 3) | (contributors >= 5)))
                total_valid += int(np.count_nonzero(valid))
                if progress:
                    progress({"stage": "mosaic_blend", "completed_rows": stop, "total_rows": grid.height})
        if report_iw:
            record["iw_support"] = {"by_swath": contributions, "overlap_cells": overlap_cells,
                                    "valid_cells": total_valid, "gap_cells": grid.width * grid.height - total_valid}
            if not all(contributions.values()):
                raise ProcessingError("MOSAIC_LAYER_SUPPORT", "A requested IW has no accepted wrapped pixels")
        if not total_valid:
            raise ProcessingError("MOSAIC_EMPTY", "No valid common-grid output remains after support and seam checks")
        assert_inputs_unchanged(record["inputs"])
        record.update(status="COMPLETED", valid_pixels=total_valid,
                      valid_fraction=total_valid / (grid.width * grid.height),
                      paths={name: str(root / (name + ".npy")) for name, _ in specs},
                      coherence_estimator="Weighted mean of source coherence; blend_resultant records independent seam consistency",
                      visibility_mask_semantics="True denotes an exclusion; any contributing diagnostic corner is propagated, never interpreted as all-clear",
                      unwrapped_layers_used=False)
        write_json(root / "manifest.json", record)
        return record
    except Exception as exc:
        record["status"] = "CANCELLED" if getattr(exc, "code", None) == "CANCELLED" else "FAILED"
        record["error"] = {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}
        write_json(root / "manifest.json", record)
        raise
    finally:
        close_memmaps(output)
        (root / "run.lock").unlink(missing_ok=True)
