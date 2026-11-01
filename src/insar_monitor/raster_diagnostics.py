"""Offline diagnostics for a caller-declared grid and binary complex-signal flag."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
from pyproj import CRS

from .raster_support import aoi_pixel_centre_mask
from .sample_equality import _envi
from .transfer import IntegrityError, file_sha256


def _header_grid(header):
    """Decode the supported north-up WGS84 UTM ENVI map-info contract."""
    text = header.read_text(encoding='utf-8')
    values = []
    for key in ('map info', 'coordinate system string'):
        matches = re.findall(r'^'+key+r'\s*=\s*\{([^}]*)\}', text, re.MULTILINE)
        declarations = re.findall(r'^'+key+r'\s*=', text, re.MULTILINE)
        if len(matches) != len(declarations) or len(matches) > 1:
            raise IntegrityError('Malformed or duplicate ENVI grid metadata')
        values.append(matches[0] if matches else None)
    if all(v is None for v in values):
        return None
    if any(v is None for v in values):
        raise IntegrityError('ENVI georeferencing requires both map info and coordinate system string')
    parts = [v.strip() for v in values[0].split(',')]
    try:
        if (len(parts) not in (10,11) or parts[0] != 'UTM'
                or parts[9] not in ('World Geodetic System 1984','WGS-84')
                or len(parts)==11 and parts[10] != 'units=Meters'):
            raise ValueError
        rx, ry, x, y, dx, dy = map(float, parts[1:7])
        if not all(math.isfinite(v) for v in (rx,ry,x,y,dx,dy)) or min(dx,dy) <= 0:
            raise ValueError
        zone = int(parts[7])
        if not 1 <= zone <= 60 or parts[8] not in ('North','South'):
            raise ValueError
        crs = CRS.from_wkt(values[1])
        expected = CRS.from_epsg((32600 if parts[8]=='North' else 32700)+zone)
        if not crs.equals(expected, ignore_axis_order=True):
            raise ValueError
        if any(axis.unit_conversion_factor != 1. for axis in crs.axis_info):
            raise ValueError
        # ENVI tiepoint pixels are one-based; fractional reference pixels are retained.
        gt = [x-(rx-1)*dx, dx, 0., y+(ry-1)*dy, 0., -dy]
        if not all(math.isfinite(v) for v in gt):
            raise ValueError
    except Exception as exc:
        raise IntegrityError('Unsupported ENVI grid; require north-up WGS84 UTM in metres without rotation') from exc
    return gt, crs


def _nodata(header, override, *, signal=False):
    text = header.read_text(encoding='utf-8')
    entries = re.findall(r'^data ignore value\s*=\s*(.*?)\s*$', text, re.MULTILINE)
    if len(entries) > 1:
        raise IntegrityError('Duplicate ENVI NoData declaration')
    try:
        declared = float(entries[0]) if entries else None
        if isinstance(override, bool):
            raise ValueError
        selected = float(override) if override is not None else declared
        if declared is not None and override is not None and not (
                declared == selected or math.isnan(declared) and math.isnan(selected)):
            raise ValueError
        if selected is not None and (math.isinf(selected) or signal and selected in (0,1)):
            raise ValueError
    except (ValueError, TypeError):
        raise IntegrityError('Invalid or conflicting NoData; signal flags 0/1 cannot be NoData') from None
    return selected


def _missing(values, nodata):
    if nodata is None:
        return np.zeros(values.shape, dtype=bool)
    return np.isnan(values) if math.isnan(nodata) else values == nodata


def inspect_raster_aoi_support(signal_band, grid_document, *, phase_band=None, require_georeferencing=False,
                              signal_nodata=None, phase_nodata=None):
    """Count AOI signal support without deriving physical validity from phase zero."""
    grid_path = Path(grid_document)
    if grid_path.is_symlink() or not grid_path.is_file() or grid_path.stat().st_size > 65536:
        raise IntegrityError('Missing, symlink or oversized declared grid document')
    grid_bytes = grid_path.read_bytes()
    try:
        grid = json.loads(grid_bytes)
        if not isinstance(grid, dict) or set(grid) != {'aoi', 'crs', 'geotransform'}:
            raise ValueError
    except (ValueError, UnicodeError):
        raise IntegrityError('Grid JSON requires exactly aoi, crs and geotransform') from None
    signal_path = Path(signal_band)
    signal, header = _envi(signal_path, allow_float32=True)
    paths = [grid_path, signal_path, header]
    phase = None
    if phase_band is not None:
        phase_path = Path(phase_band)
        phase, phase_header = _envi(phase_path, allow_float32=True)
        if phase.shape != signal.shape:
            raise IntegrityError('Declared phase and signal raster dimensions disagree')
        paths.extend([phase_path, phase_header])
    fingerprints = [(p.stat().st_size, p.stat().st_mtime_ns) for p in paths]
    signal_nodata = _nodata(header, signal_nodata, signal=True)
    if phase is not None:
        phase_nodata = _nodata(phase_header, phase_nodata)
    elif phase_nodata is not None:
        raise IntegrityError('Phase NoData requires a phase band')
    header_grids = [_header_grid(p) for p in paths if p.suffix == '.hdr']
    if require_georeferencing and any(value is None for value in header_grids):
        raise IntegrityError('ENVI georeferencing is required; declared dimensions alone are insufficient')
    if any(value is not None for value in header_grids):
        if any(value is None for value in header_grids):
            raise IntegrityError('Cannot verify alignment when one band lacks ENVI georeferencing')
        declared_crs = CRS.from_user_input(grid['crs'])
        for gt,crs in header_grids:
            if gt != grid['geotransform'] or not crs.equals(declared_crs, ignore_axis_order=True):
                raise IntegrityError('ENVI grid does not match declared affine transform or CRS')
        alignment = 'ENVI_HEADER_GRIDS_MATCH_DECLARATION'
    else:
        alignment = 'CALLER_DECLARED_NOT_VERIFIED'
    inside = aoi_pixel_centre_mask(grid['aoi'], list(signal.shape), grid['geotransform'], grid['crs'])
    missing_signal = _missing(signal, signal_nodata)
    if not (np.isin(signal, [0, 1]) | missing_signal).all():
        raise IntegrityError('Signal band must contain binary 0/1 flags or explicitly declared NoData')
    present = inside & (signal == 1)
    missing_inside = int(np.count_nonzero(inside & missing_signal))
    report = {
        'status': 'RASTER_AOI_SIGNAL_SUPPORT_INCOMPLETE_NOT_INSAR_READY' if missing_inside else
                  'RASTER_AOI_SIGNAL_SUPPORT_DIAGNOSED_NOT_INSAR_READY',
        'scientific_validation': 'NOT_VALIDATED',
        'shape_lines_samples': list(signal.shape),
        'declared_grid': grid,
        'grid_alignment': alignment,
        'aoi_pixel_centres': int(inside.sum()),
        'outside_aoi_pixel_centres': int((~inside).sum()),
        'inside_signal_present': int(present.sum()),
        'inside_zero_complex_amplitude': int(np.count_nonzero(inside & (signal == 0))),
        'inside_signal_nodata': missing_inside,
        'outside_signal_nodata': int(np.count_nonzero(~inside & missing_signal)),
        'signal_nodata': 'NaN' if signal_nodata is not None and math.isnan(signal_nodata) else signal_nodata,
        'membership_rule': 'Pixel centres strictly inside WGS84 AOI; outer/hole boundaries excluded; full affine transform.',
        'limitations': [
            'Header alignment checks compare supplied metadata only; their physical geolocation and binary signal provenance are not independently verified.',
            'Signal presence is not a coherence, layover/shadow, geographic accuracy or deformation acceptance gate.',
            'A zero complex amplitude has undefined phase; a numeric phase value zero can be valid and is not rejected.',
            'Explicit phase NoData is excluded from usable numeric support even if finite; nonfinite and NoData counts may overlap.',
            'No pixel centres inside an AOI does not establish area coverage; this report remains diagnostic only.',
        ],
    }
    if phase is not None:
        finite = np.isfinite(phase)
        missing_phase = _missing(phase, phase_nodata)
        usable = finite & ~missing_phase
        report['phase_nodata'] = 'NaN' if phase_nodata is not None and math.isnan(phase_nodata) else phase_nodata
        report['phase_numeric_support'] = {
            'signal_present_finite': int(np.count_nonzero(present & finite)),
            'signal_present_nonfinite': int(np.count_nonzero(present & ~finite)),
            'signal_present_numeric_zero': int(np.count_nonzero(present & usable & (phase == 0))),
            'zero_amplitude_finite_phase': int(np.count_nonzero(inside & (signal == 0) & finite)),
            'signal_present_nodata': int(np.count_nonzero(present & missing_phase)),
            'signal_present_usable_numeric': int(np.count_nonzero(present & usable)),
        }
    report['evidence_sha256'] = {str(p.resolve()): file_sha256(p) for p in paths}
    if fingerprints != [(p.stat().st_size, p.stat().st_mtime_ns) for p in paths] or grid_path.read_bytes() != grid_bytes:
        raise IntegrityError('Diagnostic input changed during inspection')
    return report


def verify_raster_report(report_path, input_roots):
    """Rehash local raster-report inputs within explicitly supplied roots."""
    path = Path(report_path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_048_576:
        raise IntegrityError('Missing, symlink or oversized raster report')
    raw = path.read_bytes()
    document = json.loads(raw)
    allowed_statuses = {'RASTER_AOI_SIGNAL_SUPPORT_DIAGNOSED_NOT_INSAR_READY',
                        'RASTER_AOI_SIGNAL_SUPPORT_INCOMPLETE_NOT_INSAR_READY'}
    if (not isinstance(document, dict) or document.get('status') not in allowed_statuses
            or document.get('scientific_validation') != 'NOT_VALIDATED'):
        raise IntegrityError('Expected a non-scientifically-validated raster diagnostic report')
    evidence = document.get('evidence_sha256')
    if not isinstance(evidence, dict) or not 1 <= len(evidence) <= 64:
        raise IntegrityError('Missing or unbounded raster evidence')
    roots = [Path(root).resolve(strict=True) for root in input_roots]
    if not roots or any(not root.is_dir() for root in roots):
        raise IntegrityError('Supply existing input-root directories')
    entries = []
    total_size = 0
    # Validate every entry before reading any input contents.
    for name, digest in evidence.items():
        candidate = Path(name)
        if (not candidate.is_absolute() or candidate.suffix.lower() not in {'.img','.hdr','.json'}
                or not isinstance(digest,str) or re.fullmatch('[0-9a-f]{64}',digest) is None):
            raise IntegrityError('Invalid raster evidence path or SHA256')
        resolved = candidate.resolve()
        if not any(resolved.is_relative_to(root) for root in roots) or candidate.is_symlink():
            raise IntegrityError('Raster evidence is outside input roots or is a symlink')
        exists = candidate.is_file()
        if exists:
            total_size += candidate.stat().st_size
        if total_size > 1_073_741_824:
            raise IntegrityError('Raster evidence exceeds 1 GiB verification bound')
        entries.append((candidate,digest,exists))
    checks = []
    for candidate,digest,exists in entries:
        state = 'MISSING'
        if exists:
            before = (candidate.stat().st_size,candidate.stat().st_mtime_ns)
            actual = file_sha256(candidate)
            after = (candidate.stat().st_size,candidate.stat().st_mtime_ns)
            state = 'CHANGED_DURING_VERIFICATION' if before != after else 'MATCH' if actual == digest else 'HASH_MISMATCH'
        checks.append({'path':str(candidate),'result':state})
    if path.read_bytes() != raw:
        raise IntegrityError('Raster report changed during verification')
    from .provenance import sha256
    failures = sum(check['result'] != 'MATCH' for check in checks)
    return dict(status='RASTER_REPORT_INPUTS_CHANGED_OR_MISSING' if failures else
                'RASTER_REPORT_INPUT_HASHES_VERIFIED_NOT_INSAR_READY',
                scientific_validation='NOT_VALIDATED',report_sha256=sha256(raw),
                input_checks=checks,failed_input_checks=failures,
                limitations=['Hashes establish consistency with this supplied report, not authenticity of a report whose hashes could also be edited.',
                             'No transitive processor provenance, scientific quality or physical accuracy is verified.'])
