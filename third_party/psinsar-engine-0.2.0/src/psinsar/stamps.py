"""Read standard StaMPS PS MAT workspaces without a MATLAB runtime.

Only already prepared single-reference PS workspaces are imported. This module
does not interpret raw Sentinel-1 products or run StaMPS. MATLAB v5 and v7.3
numeric workspaces are supported. HDF5 phase/baseline arrays are cropped before
loading them; v5 compressed matrices must be decoded by SciPy in full.
"""
from __future__ import annotations

from contextlib import ExitStack
from datetime import date
from pathlib import Path
from typing import Any

import h5py
import numpy as np
from scipy.io import loadmat

from .model import CANONICAL_PHASE, InputError, Stack, stack_from_complex, topo_sensitivity

UPSTREAM_PIN = "c159eb81b16c446e0e8fdef7dd435eb22e0240ed"
_PHASE_CONVENTIONS = (CANONICAL_PHASE, "reference_minus_secondary")


class _MatFile:
    """Minimal numeric MAT reader with explicit MATLAB dimension ordering."""

    def __init__(self, path: Path):
        self.path = path
        self._h5: h5py.File | None = None
        self._cache: dict[str, Any] = {}
        if h5py.is_hdf5(path):
            self._h5 = h5py.File(path, "r")
            self.format = "matlab-v7.3"
        else:
            self.format = "matlab-v5"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self._h5 is not None:
            self._h5.close()

    def read(self, name: str, *, indices=None, point_count=None):
        if self._h5 is not None:
            if name not in self._h5:
                return None
            ds = self._h5[name]
            if not isinstance(ds, h5py.Dataset):
                raise InputError(f"{self.path.name}:{name} must be a numeric dataset")
            if ds.dtype.kind == "O":
                raise InputError(f"Object references are unsupported in {self.path.name}:{name}")
            selection = [slice(None)] * ds.ndim
            if indices is not None:
                # MATLAB logical first dimension is the last HDF5 dimension.
                if ds.ndim == 0 or ds.shape[-1] != point_count:
                    raise InputError(f"{self.path.name}:{name} has an unexpected point dimension")
                selection[-1] = indices
            raw = np.asarray(ds[tuple(selection)])
            if raw.dtype.names is not None:
                if set(raw.dtype.names) != {"real", "imag"}:
                    raise InputError(f"Unsupported compound type in {self.path.name}:{name}")
                raw = raw["real"] + 1j * raw["imag"]
            return raw.transpose(tuple(reversed(range(raw.ndim))))
        if name not in self._cache:
            try:
                result = loadmat(self.path, variable_names=[name], squeeze_me=False)
            except (ValueError, OSError, NotImplementedError) as exc:
                raise InputError(f"Cannot read MATLAB workspace {self.path.name}") from exc
            self._cache[name] = result.get(name)
        value = self._cache[name]
        if value is None:
            return None
        if np.asarray(value).dtype.kind == "O":
            raise InputError(f"MATLAB cells/structs are unsupported for {self.path.name}:{name}")
        if indices is not None:
            if np.ndim(value) < 1 or np.shape(value)[0] != point_count:
                raise InputError(f"{self.path.name}:{name} has an unexpected point dimension")
            return value[indices]
        return value


def _scalar(value, name: str) -> float:
    a = np.asarray(value)
    if a.size != 1 or a.dtype.kind not in "fiu":
        raise InputError(f"{name} must be a finite scalar")
    result = float(a.item())
    if not np.isfinite(result):
        raise InputError(f"{name} must be finite")
    return result


def _integer(value, name: str) -> int:
    result = _scalar(value, name)
    if not result.is_integer():
        raise InputError(f"{name} must be an integer")
    return int(result)


def _text(value) -> str | None:
    if value is None:
        return None
    a = np.asarray(value)
    if a.dtype.kind in "SU":
        return "".join(x.decode() if isinstance(x, bytes) else str(x) for x in a.ravel()).strip()
    if a.dtype.kind in "iu":
        return "".join(chr(int(x)) for x in a.ravel() if x).strip()
    raise InputError("Processor name must be a MATLAB character array")


def _datenum(value, name: str) -> np.ndarray:
    values = np.asarray(value, dtype=float).ravel()
    if values.size == 0 or not np.all(np.isfinite(values)):
        raise InputError(f"{name} must contain finite MATLAB datenums")
    if np.any(np.abs(values - np.rint(values)) > 1e-7):
        raise InputError(f"{name} must use whole UTC acquisition days")
    try:
        return np.asarray([date.fromordinal(int(round(v)) - 366).isoformat() for v in values], dtype="datetime64[D]")
    except (ValueError, OverflowError) as exc:
        raise InputError(f"{name} contains invalid MATLAB datenums") from exc


def _point_values(value, name: str, source_count: int, indices: np.ndarray) -> np.ndarray:
    a = np.asarray(value, dtype=float).ravel()
    if a.size == 1:
        return np.full(len(indices), float(a[0]))
    if a.size == source_count:
        return a[indices]
    if a.size == len(indices):
        return a
    raise InputError(f"{name} must be scalar, source-point length, or selected-point length")


def _dates_and_reference(ps: _MatFile):
    day = ps.read("day")
    if day is None:
        raise InputError("ps workspace is missing day")
    dates = _datenum(day, "day")
    if len(np.unique(dates)) != len(dates):
        raise InputError("Duplicate acquisition days in StaMPS workspace")
    ix_value = ps.read("master_ix")
    reference = None if ix_value is None else _integer(ix_value, "master_ix") - 1
    master_day = ps.read("master_day")
    date_inserted = False
    if master_day is not None:
        reference_days = _datenum(master_day, "master_day")
        if len(reference_days) != 1:
            raise InputError("master_day must contain one date")
        matches = np.flatnonzero(dates == reference_days[0])
        if matches.size:
            actual = int(matches[0])
            if reference is not None and reference != actual:
                raise InputError("master_ix and master_day disagree")
            reference = actual
        else:
            if reference is None:
                reference = len(dates)
            if not 0 <= reference <= len(dates):
                raise InputError("master_ix is outside the acquisition list")
            dates = np.insert(dates, reference, reference_days[0])
            date_inserted = True
    if reference is None or not 0 <= reference < len(dates):
        raise InputError("Supply valid master_ix or master_day in the ps workspace")
    order = np.argsort(dates, kind="stable")
    return dates, reference, order, date_inserted


def read_stamps_patch(
    directory,
    *,
    phase_convention: str,
    wavelength_m: float | None = None,
    slant_range_m=None,
    incidence_rad=None,
    max_points: int | None = None,
    bounds_xy_m=None,
    stage: int = 1,
) -> Stack:
    """Read ``psN/phN/bpN/daN`` prepared PS workspaces into a :class:`Stack`.

    ``phase_convention`` is mandatory and describes the supplied interferogram
    phase. It is never inferred from a processor name. The corresponding
    signed StaMPS baseline convention is converted with
    ``-4*pi*Bperp/(wavelength*range*sin(incidence))`` before canonicalization.

    Geometry overrides may be scalars or point vectors. Otherwise wavelength
    comes from ``parms.mat`` (with ``localparms.mat`` overrides), range from
    ``psN.mean_range`` and incidence from ``incN.inc``, a proven GAMMA/SNAP
    ``laN.la`` incidence field, or ``psN.mean_incidence``. Missing values are
    errors. Scene means remain approximations and are identified in metadata.
    A generic ``la`` look angle is never silently treated as incidence.

    ``bounds_xy_m=(xmin, ymin, xmax, ymax)`` crops existing local metric
    coordinates inclusively. ``max_points`` then keeps the closest points to
    the bounding-box centre, or the median source coordinate when no box was
    supplied. Ties are resolved by source order. Source point IDs are kept.
    ``stage`` is explicit; the importer never guesses the newest workspace.
    """
    if phase_convention not in _PHASE_CONVENTIONS:
        raise InputError("phase_convention must explicitly state secondary_minus_reference or reference_minus_secondary")
    if isinstance(stage, bool) or not isinstance(stage, (int, np.integer)) or stage < 1:
        raise InputError("stage must be a positive integer")
    if max_points is not None and (isinstance(max_points, bool) or not isinstance(max_points, (int, np.integer)) or max_points < 3):
        raise InputError("max_points must be an integer of at least three")
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise InputError(f"StaMPS patch directory does not exist: {root}")
    files: dict[str, _MatFile] = {}
    with ExitStack() as handles:
        def open_file(path: Path, required=False):
            if not path.is_file():
                if required:
                    raise InputError(f"Missing StaMPS workspace: {path.name}")
                return None
            key = str(path)
            if key not in files:
                files[key] = handles.enter_context(_MatFile(path))
            return files[key]

        ps = open_file(root / f"ps{stage}.mat", required=True)
        assert ps is not None
        xy_source = ps.read("xy")
        if xy_source is None:
            raise InputError("ps workspace is missing metric xy coordinates")
        xy_source = np.asarray(xy_source)
        if xy_source.ndim != 2 or xy_source.shape[1] not in (2, 3):
            raise InputError("StaMPS xy must be N x 2 or N x 3 [ID,x,y]")
        source_count = len(xy_source)
        n_ps = ps.read("n_ps")
        if n_ps is not None and _integer(n_ps, "n_ps") != source_count:
            raise InputError("n_ps disagrees with xy coordinates")
        xy = np.asarray(xy_source[:, -2:], dtype=float)
        if not np.all(np.isfinite(xy)):
            raise InputError("StaMPS xy contains non-finite coordinates")
        indices = np.arange(source_count)
        bounds = None
        if bounds_xy_m is not None:
            bounds = np.asarray(bounds_xy_m, dtype=float)
            if bounds.shape != (4,) or not np.all(np.isfinite(bounds)) or np.any(bounds[2:] < bounds[:2]):
                raise InputError("bounds_xy_m must be (xmin,ymin,xmax,ymax) with finite ordered bounds")
            inside = np.all((xy >= bounds[:2]) & (xy <= bounds[2:]), axis=1)
            indices = indices[inside]
        if max_points is not None and len(indices) > max_points:
            centre = (bounds[:2] + bounds[2:]) / 2 if bounds is not None else np.median(xy[indices], axis=0)
            distance = np.sum((xy[indices] - centre) ** 2, axis=1)
            chosen = np.argsort(distance, kind="stable")[:max_points]
            indices = np.sort(indices[chosen])
        if len(indices) < 3:
            raise InputError("The requested StaMPS crop contains fewer than three points")

        dates, reference, order, date_inserted = _dates_and_reference(ps)
        epoch_count = len(dates)
        phase_workspace = open_file(root / f"ph{stage}.mat") or ps
        ph = phase_workspace.read("ph", indices=indices, point_count=source_count)
        if ph is None:
            raise InputError(f"No ph variable in ph{stage}.mat or ps{stage}.mat")
        ph = np.asarray(ph)
        if ph.dtype.kind != "c" or ph.ndim != 2 or ph.shape[0] != len(indices):
            raise InputError("StaMPS ph must be an N x T complex phasor matrix")
        phase_inserted = ph.shape[1] == epoch_count - 1
        if phase_inserted:
            ph = np.insert(ph, reference, 1.0 + 0j, axis=1)
        elif ph.shape[1] != epoch_count:
            raise InputError("StaMPS phase columns do not match acquisition dates")
        ref_values = ph[:, reference]
        nonzero_ref = np.abs(ref_values) > 0
        if not np.all(np.isfinite(ref_values)) or np.any(np.abs(np.angle(ref_values[nonzero_ref])) > 1e-6):
            raise InputError("StaMPS reference phase is inconsistent with a self-interferogram")
        # Source loaders use either zero placeholders or positive real values.
        # The self-interferogram has exact phase zero, with no random observation.
        ph[:, reference] = 1 + 0j

        bp_file = open_file(root / f"bp{stage}.mat")
        baseline_kind = "pointwise"
        if bp_file is not None:
            baseline = bp_file.read("bperp_mat", indices=indices, point_count=source_count)
            if baseline is None:
                raise InputError(f"bp{stage}.mat is missing bperp_mat")
            baseline = np.asarray(baseline, dtype=float)
            if baseline.ndim != 2 or baseline.shape[0] != len(indices):
                raise InputError("bperp_mat must have shape (points, epochs)")
        else:
            baseline = ps.read("bperp")
            if baseline is None:
                raise InputError("StaMPS signed perpendicular baselines are missing")
            baseline = np.asarray(baseline, dtype=float).reshape(1, -1)
            baseline_kind = "scene_mean"
        if baseline.shape[1] == epoch_count - 1:
            baseline = np.insert(baseline, reference, 0.0, axis=1)
        elif baseline.shape[1] != epoch_count:
            raise InputError("Perpendicular baseline columns do not match dates")
        if not np.all(np.isfinite(baseline)) or np.any(np.abs(baseline[:, reference]) > 1e-6):
            raise InputError("Baseline must be finite and zero at the reference epoch")

        # Parent project parameters are applied first, then patch parameters.
        parameter_files = []
        for directory_path in (root.parent, root):
            for name in ("parms.mat", "localparms.mat"):
                value = open_file(directory_path / name)
                if value is not None:
                    parameter_files.append(value)

        def parameter(name):
            answer = None
            for parameter_file in parameter_files:
                value = parameter_file.read(name)
                if value is not None:
                    answer = value
            return answer

        wavelength_source = "explicit_override"
        if wavelength_m is None:
            wavelength_value = parameter("lambda")
            if wavelength_value is None:
                raise InputError("Supply wavelength_m; StaMPS lambda parameter is missing")
            wavelength_m = _scalar(wavelength_value, "lambda")
            wavelength_source = "parms.lambda"
        else:
            wavelength_m = _scalar(wavelength_m, "wavelength_m")

        range_source = "explicit_override"
        if slant_range_m is None:
            mean_range = ps.read("mean_range")
            if mean_range is None:
                raise InputError("Supply slant_range_m; ps.mean_range is missing")
            slant_range_m = _scalar(mean_range, "mean_range")
            range_source = "ps.mean_range_scene_mean_approximation"
        ranges = _point_values(slant_range_m, "slant_range_m", source_count, indices)

        processor = _text(parameter("insar_processor"))
        incidence_source = "explicit_override"
        if incidence_rad is None:
            inc_file = open_file(root / f"inc{stage}.mat")
            if inc_file is not None:
                incidence_value = inc_file.read("inc")
                if incidence_value is None:
                    raise InputError(f"inc{stage}.mat is missing inc")
                incidence_rad = np.asarray(incidence_value).ravel()
                incidence_source = "inc.inc"
            elif processor is not None and processor.lower() in {"gamma", "snap"}:
                la_file = open_file(root / f"la{stage}.mat")
                if la_file is not None:
                    incidence_value = la_file.read("la")
                    if incidence_value is None:
                        raise InputError(f"la{stage}.mat is missing la")
                    incidence_rad = np.asarray(incidence_value).ravel()
                    incidence_source = "la.la_incidence_from_gamma_loader"
            if incidence_rad is None:
                mean_incidence = ps.read("mean_incidence")
                if mean_incidence is not None:
                    incidence_rad = _scalar(mean_incidence, "mean_incidence")
                    incidence_source = "ps.mean_incidence_scene_mean_approximation"
                else:
                    raise InputError("Supply incidence_rad or incN.mat; generic la is a look angle, not proven incidence")
        incidence = _point_values(incidence_rad, "incidence_rad", source_count, indices)
        sensitivity = topo_sensitivity(baseline, ranges, incidence, wavelength_m)

        da_file = open_file(root / f"da{stage}.mat")
        # StaMPS weeding does not always write da2. Joining stage-1 dispersion
        # by source ID is intentionally explicit below, never positional.
        ij_source = ps.read("ij")
        if ij_source is not None:
            ij_source = np.asarray(ij_source)
            if ij_source.ndim != 2 or ij_source.shape[0] != source_count or ij_source.shape[1] < 1:
                raise InputError("ij must have one row per source point")
            ids_full = np.asarray(ij_source[:, 0])
        elif xy_source.shape[1] == 3:
            ids_full = np.asarray(xy_source[:, 0])
        else:
            ids_full = np.arange(1, source_count + 1)
        if not np.all(np.isfinite(ids_full)) or np.any(ids_full != np.rint(ids_full)):
            raise InputError("StaMPS point IDs must be finite integers")
        point_ids = ids_full[indices].astype(np.int64)
        dispersion_source = f"da{stage}.D_A"
        if da_file is not None:
            da = da_file.read("D_A", indices=indices, point_count=source_count)
        else:
            da = ps.read("D_A", indices=indices, point_count=source_count)
            dispersion_source = f"ps{stage}.D_A"
        if da is None and stage != 1:
            first_ps = open_file(root / "ps1.mat")
            first_da = open_file(root / "da1.mat")
            if first_ps is not None and first_da is not None:
                first_ij = first_ps.read("ij")
                if first_ij is None:
                    raise InputError("Stage-1 ID join needs ps1.ij")
                first_ids = np.asarray(first_ij)[:, 0]
                if len(np.unique(first_ids)) != len(first_ids):
                    raise InputError("Stage-1 IDs are not unique for amplitude-dispersion join")
                lookup = {float(key): i for i, key in enumerate(first_ids)}
                if any(float(key) not in lookup for key in point_ids):
                    raise InputError("Some selected IDs have no stage-1 amplitude dispersion")
                rows = np.asarray([lookup[float(key)] for key in point_ids])
                sorted_order = np.argsort(rows)
                da_sorted = first_da.read("D_A", indices=rows[sorted_order], point_count=len(first_ids))
                if da_sorted is not None:
                    da = np.asarray(da_sorted).ravel()[np.argsort(sorted_order)]
                    dispersion_source = "da1.D_A_joined_by_ps1.ij_ID"
        if da is None:
            raise InputError("Prepared amplitude dispersion D_A is missing; IFG magnitude is not SLC amplitude")
        da = np.asarray(da, dtype=float).ravel()
        if da.shape != (len(indices),) or not np.all(np.isfinite(da)) or np.any(da < 0):
            raise InputError("D_A must contain one finite non-negative value per point")
        lonlat = ps.read("lonlat", indices=indices, point_count=source_count)
        if lonlat is not None:
            lonlat = np.asarray(lonlat, dtype=float)
        sorted_reference = int(np.flatnonzero(order == reference)[0])
        metadata = {
            "importer": "psinsar.stamps/1",
            "source_directory": str(root),
            "source_stage": int(stage),
            "source_processor": processor,
            "source_point_count": source_count,
            "imported_point_count": len(indices),
            "source_phase_convention_declared_by_caller": phase_convention,
            "source_phase_sign_independently_verified": False,
            "xy_coordinates": "upstream_local_metric_coordinates_preserved",
            "baseline_source": baseline_kind,
            "baseline_convention": "signed_StaMPS_Bperp; q=-K*lambda*range*sin(incidence)/(4*pi)",
            "geometry": {"wavelength": wavelength_source, "range": range_source, "incidence": incidence_source},
            "amplitude_dispersion_source": dispersion_source,
            "reference_date_inserted": date_inserted,
            "reference_phase_column_inserted": phase_inserted,
            "source_dates_reordered": bool(np.any(order != np.arange(epoch_count))),
            "crop": {"max_points": None if max_points is None else int(max_points), "bounds_xy_m": None if bounds is None else bounds.tolist()},
            "format_reference_commit": UPSTREAM_PIN,
            "format_reference_is_not_data_generation_commit": True,
            "source_files": [{"path": str(file.path), "format": file.format, "size_bytes": file.path.stat().st_size} for file in files.values()],
        }
        return stack_from_complex(
            ph[:, order], xy_m=xy[indices], dates=dates[order],
            topo_phase_per_m=sensitivity[:, order], wavelength_m=wavelength_m,
            reference_epoch=sorted_reference, phase_convention=phase_convention,
            amplitude_dispersion=da, lonlat_deg=lonlat, point_ids=point_ids,
            metadata=metadata,
        )
