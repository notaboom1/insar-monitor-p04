"""Stream selections from a verified native product into CSV packages or XLSX."""
from __future__ import annotations

import csv
from contextlib import ExitStack
import io
import itertools
import json
import math
import zipfile

import h5py
import numpy as np

from .observation_bundle import _xlsx_cell, _xlsx_column
from xml.sax.saxutils import quoteattr

POINT_COLUMNS = ("job_id", "product_index", "point_id", "row", "column", "x_m", "y_m",
                 "latitude_deg", "longitude_deg", "velocity_mm_year", "velocity_std_mm_year",
                 "component_label", "product_status", "point_valid", "temporal_coherence",
                 "residual_height_m", "ps_selection_coherence", "los_residual_rms_mm", "phase_residual_rms_rad")
SERIES_COLUMNS = ("job_id", "product_index", "point_id", "row", "column", "date_label",
                  "acquisition_time_utc", "displacement_mm", "standard_deviation_mm", "valid")
CSV_COLUMNS = POINT_COLUMNS + SERIES_COLUMNS[5:]
EXCEL_ROWS = 1_048_576


def _number(value):
    value = float(value)
    return value if math.isfinite(value) else None


def _canonical_id(value):
    if not isinstance(value, str) or len(value) > 20:
        raise ValueError("PS point IDs must be signed 64-bit decimal strings")
    try:
        number = int(value)
    except ValueError as exc:
        raise ValueError("Invalid PS point ID") from exc
    if str(number) != value or not -(2**63) <= number < 2**63:
        raise ValueError("Invalid PS point ID")
    return number


def validate_selection(selection, kind):
    if not isinstance(selection, dict) or selection.get("scope") not in {"group", "filtered", "all"}:
        raise ValueError("Select a group, filtered set or all results")
    scope = selection["scope"]
    points = selection.get("points", [])
    if not isinstance(points, list) or (scope == "group" and not 1 <= len(points) <= 10000):
        raise ValueError("Select between 1 and 10000 points for a group")
    if scope != "group" and points:
        raise ValueError("Points are only accepted for a group")
    normalized = []
    for point in points:
        if not isinstance(point, dict):
            raise ValueError("Invalid point selector")
        if kind == "ps":
            normalized.append(_canonical_id(point.get("point_id")))
        else:
            row, column = point.get("row"), point.get("column")
            if type(row) is not int or type(column) is not int or row < 0 or column < 0:
                raise ValueError("Invalid radar pixel selector")
            normalized.append((row, column))
    if len(set(normalized)) != len(normalized):
        raise ValueError("Duplicate point selectors")
    bounds = {}
    raw = selection.get("filters", {})
    if not isinstance(raw, dict):
        raise ValueError("Invalid filters")
    if scope == "filtered":
        for key in ("velocity_min", "velocity_max"):
            value = raw.get(key)
            if value is not None:
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError("Velocity bounds must be finite numbers")
                bounds[key] = value
        if bounds.get("velocity_min", -math.inf) > bounds.get("velocity_max", math.inf):
            raise ValueError("Minimum velocity exceeds maximum")
        if type(raw.get("valid_only", True)) is not bool:
            raise ValueError("Invalid validity filter")
        bounds["valid_only"] = raw.get("valid_only", True)
    elif raw:
        raise ValueError("Filters are only accepted for the filtered scope")
    return scope, normalized, bounds


def write_selection(path, source, template, selection, fmt, progress, cancelled, geometry_source=None):
    """Read only the verified source. Progress is based on scanned points."""
    kind = template["product"]["kind"]
    scope, chosen, bounds = validate_selection(selection, kind)
    if fmt not in {"csv", "xlsx"}:
        raise ValueError("Unsupported export format")
    labels = template["time"]["date_labels"]
    instants = template["time"]["acquisition_instants_utc"]
    measurement = template["measurement"]
    dscale = measurement["declared_unit_conversion"]["scale"]
    vscale = measurement["velocity_conversion"]["scale"]
    contract = template.get("geometry_time_contract") or {}
    grid = contract.get("grid") or {}
    metadata = {key: template.get(key) for key in ("schema_version", "product", "processing",
        "artifacts", "geometry_time_contract", "grid", "time", "spatial_reference",
        "scientific_readiness", "scientific_acceptance")}
    metadata.update({"export_schema": "sarvex-selection-export/1", "selection": selection,
        "project": template.get("export_project"),
        "application_mode": "alpha_testing", "measurement": {
            key: measurement.get(key) for key in ("displacement_unit", "displacement_positive",
                "declared_unit_conversion", "velocity_conversion")},
        "notes": "Values are read from the completed product. Missing values are blank; invalid observations are marked. "
                 "Per-pixel LOS geometry and cross-pixel covariance are not included."})

    with ExitStack() as stack:
        handle = stack.enter_context(h5py.File(source, "r"))
        latitude = longitude = None
        if kind == "sbas":
            height, width = handle["velocity"].shape
            if geometry_source is not None:
                geometry = stack.enter_context(h5py.File(geometry_source, "r"))
                for key in ("latitude", "longitude"):
                    dataset = geometry.get(key)
                    if (not isinstance(geometry.get(key, getlink=True), h5py.HardLink)
                            or not isinstance(dataset, h5py.Dataset) or dataset.is_virtual or dataset.external
                            or dataset.shape != (height, width)):
                        raise ValueError("Invalid verified latitude/longitude grid")
                latitude, longitude = geometry["latitude"], geometry["longitude"]
            if scope == "group" and any(r >= height or c >= width for r, c in chosen):
                raise ValueError("Radar pixel is outside the product")
            total = len(chosen) if scope == "group" else height * width
            def locations():
                return iter(chosen) if scope == "group" else ((r, c) for r in range(height) for c in range(width))
        else:
            ids = np.asarray(handle["point_ids"], dtype=np.int64)
            if scope == "group":
                wanted = set(chosen)
                positions = {int(value): i for i, value in enumerate(ids) if int(value) in wanted}
                if len(positions) != len(chosen) or sum(int(value) in wanted for value in ids) != len(chosen):
                    raise ValueError("PS point ID is missing or ambiguous")
                indices = [positions[value] for value in chosen]
            else:
                indices = range(len(ids))
            total = len(indices)
            def locations():
                return iter(indices)

        def records(phase):
            for scanned, location in enumerate(locations(), 1):
                if scanned == 1 or scanned % 100 == 0 or scanned == total:
                    if cancelled():
                        raise ValueError("Export cancelled")
                    progress(phase, scanned, total)
                point_id = row = column = x = y = lat = lon = component = None
                coherence = height_error = selection_coherence = los_rms = phase_rms = None
                if kind == "sbas":
                    row, column = location
                    status = int(handle["status"][row, column])
                    valid = status == 1
                    velocity = _number(handle["velocity"][row, column] * vscale)
                    velocity_std = _number(handle["velocityStd"][row, column] * vscale)
                    if "component_labels" in handle:
                        component = int(handle["component_labels"][row, column])
                    if "temporalCoherence" in handle:
                        coherence = _number(handle["temporalCoherence"][row, column])
                    if "residualRMS" in handle:
                        los_rms = _number(handle["residualRMS"][row, column] * 1000)
                    if latitude is not None:
                        lat, lon = _number(latitude[row, column]), _number(longitude[row, column])
                    elif (grid.get("coordinate_reference") == "EPSG:4326"
                            and all(isinstance(grid.get(k), (int, float)) for k in ("west", "north", "x_step", "y_step"))):
                        lon = grid["west"] + (column + .5) * grid["x_step"]
                        lat = grid["north"] + (row + .5) * grid["y_step"]
                else:
                    index = location
                    point_id = str(int(ids[index]))
                    x, y = map(_number, handle["xy_m"][index])
                    if "lonlat_deg" in handle:
                        lon, lat = map(_number, handle["lonlat_deg"][index])
                    valid = bool(handle["fit_ok"][index]) if "fit_ok" in handle else True
                    status = int(valid)
                    component = int(handle["component_labels"][index]) if "component_labels" in handle else None
                    velocity = _number(handle["velocity_mm_year"][index] * vscale)
                    velocity_std = _number(handle["velocity_std_mm_year"][index] * vscale)
                    coherence, height_error, selection_coherence, phase_rms = (
                        _number(handle[key][index]) if key in handle else None
                        for key in ("temporal_coherence", "dem_error_m", "selection_coherence", "residual_rms_rad"))
                if scope == "filtered":
                    if bounds.get("valid_only") and not valid:
                        continue
                    if ("velocity_min" in bounds or "velocity_max" in bounds) and (
                        velocity is None or velocity < bounds.get("velocity_min", -math.inf)
                        or velocity > bounds.get("velocity_max", math.inf)):
                        continue
                point = [template["product"]["job_id"], template["product"]["product_index"], point_id,
                         row, column, x, y, lat, lon, velocity, velocity_std, component, status, valid,
                         coherence, height_error, selection_coherence, los_rms, phase_rms]
                if kind == "sbas":
                    values = handle["timeseries"][:, row, column] * dscale
                    errors = (handle["timeseriesStd"][:, row, column] * dscale
                              if "timeseriesStd" in handle and template.get("export_uncertainty_available") else None)
                else:
                    values = handle["displacement_mm"][location] * dscale
                    errors = None
                yield point, values, errors, valid

        def series(point, values, errors, valid):
            for i, label in enumerate(labels):
                value = _number(values[i])
                ok = bool(valid and value is not None)
                sigma = _number(errors[i]) if errors is not None else None
                yield [*point[:5], label, instants[i], value if ok else None, sigma if ok else None, ok]

        count = 0
        if fmt == "csv":
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                with archive.open("observations.csv", "w", force_zip64=True) as raw:
                    with io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
                        writer = csv.writer(stream)
                        writer.writerow(CSV_COLUMNS)
                        for point, values, errors, valid in records(0):
                            count += 1
                            for item in series(point, values, errors, valid):
                                writer.writerow(point + item[5:])
                metadata["exported_points"] = count
                archive.writestr("metadata.json", json.dumps(metadata, ensure_ascii=False, allow_nan=False, indent=2))
        else:
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                names = []
                def sheet(name, rows):
                    names.append(name)
                    with archive.open(f"xl/worksheets/sheet{len(names)}.xml", "w", force_zip64=True) as stream:
                        stream.write(b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>')
                        for n, row in enumerate(rows, 1):
                            cells = "".join(_xlsx_cell(f"{_xlsx_column(c)}{n}", value) for c, value in enumerate(row, 1))
                            stream.write(f'<row r="{n}">{cells}</row>'.encode("utf-8"))
                        stream.write(b"</sheetData></worksheet>")
                def split_sheets(prefix, header, rows):
                    rows = iter(rows)
                    end = object()
                    first = next(rows, end)
                    index = 1
                    while first is not end:
                        sheet(f"{prefix} {index}", itertools.chain([header, first], itertools.islice(rows, EXCEL_ROWS - 2)))
                        first = next(rows, end)
                        index += 1
                    if index == 1:
                        sheet(f"{prefix} 1", [header])
                def points():
                    nonlocal count
                    for point, _, _, _ in records(0):
                        count += 1
                        yield point
                split_sheets("Points", POINT_COLUMNS, points())
                def all_series():
                    for point, values, errors, valid in records(1):
                        yield from series(point, values, errors, valid)
                split_sheets("Series", SERIES_COLUMNS, all_series())
                metadata["exported_points"] = count
                encoded = json.dumps(metadata, ensure_ascii=False, allow_nan=False, sort_keys=True)
                sheet("Metadata", itertools.chain([("field", "value")], (
                    ("metadata_part_" + str(i // 15000), encoded[i:i+15000]) for i in range(0, len(encoded), 15000))))
                declaration = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                archive.writestr("xl/workbook.xml", declaration +
                    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>' +
                    "".join(f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"/>'
                            for i, name in enumerate(names, 1)) + '</sheets></workbook>')
                archive.writestr("xl/_rels/workbook.xml.rels", declaration +
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
                    "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                            f'Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(names) + 1)) + '</Relationships>')
                archive.writestr("[Content_Types].xml", declaration +
                    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                    '<Default Extension="xml" ContentType="application/xml"/>'
                    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>' +
                    "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
                            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                            for i in range(1, len(names) + 1)) + '</Types>')
                archive.writestr("_rels/.rels", declaration +
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                    'Target="xl/workbook.xml"/></Relationships>')
    return count
