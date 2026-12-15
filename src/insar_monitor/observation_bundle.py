"""Bounded, hash-addressed views of one verified native-product time series."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import zipfile
from xml.sax.saxutils import escape, quoteattr


MAX_BUNDLE_EPOCHS = 512
MAX_BUNDLE_JSON_BYTES = 16 * 1024**2


def _plain(value):
    """Return JSON-native values and represent nonfinite measurements as null."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): _plain(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(child) for child in value]
    item = getattr(value, "item", None)
    if callable(item):
        return _plain(item())
    raise TypeError(f"Observation bundle cannot encode {type(value).__name__}")


def canonical_json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def make_bundle(snapshot):
    """Freeze one product/selection snapshot and bind it to its canonical hash."""
    core = _plain(snapshot)
    if core.get("schema_version") != "insar-observation-bundle/1":
        raise ValueError("Unsupported observation bundle schema")
    epochs = core.get("epochs")
    if not isinstance(epochs, list) or not 1 <= len(epochs) <= MAX_BUNDLE_EPOCHS:
        raise ValueError("Observation bundle epoch count exceeds its bounded contract")
    digest = hashlib.sha256(canonical_json_bytes(core)).hexdigest()
    bundle = {**core, "bundle_sha256": digest}
    if len(canonical_json_bytes(bundle)) > MAX_BUNDLE_JSON_BYTES:
        raise ValueError("Observation bundle exceeds its JSON byte budget")
    return bundle


def encode_json(bundle):
    if not isinstance(bundle, dict) or not isinstance(bundle.get("bundle_sha256"), str):
        raise ValueError("Observation bundle hash is missing")
    core = {key: value for key, value in bundle.items() if key != "bundle_sha256"}
    digest = hashlib.sha256(canonical_json_bytes(core)).hexdigest()
    if digest != bundle["bundle_sha256"]:
        raise ValueError("Observation bundle hash does not match its contents")
    return canonical_json_bytes(bundle)


def encode_csv(bundle):
    """Render the compatibility CSV exclusively from the normalized bundle."""
    product = bundle["product"]
    spatial = bundle["spatial"]
    measurement = bundle["measurement"]
    uncertainty = measurement["displacement_uncertainty"]
    metadata = bundle["metadata"]
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["job_id", "product", "point_id", "row", "column", "x_m", "y_m",
        "latitude_deg", "longitude_deg", "date_label", "axis_time_basis", "acquisition_time_utc",
        "displacement_mm", "standard_deviation_mm", "valid", "los_positive", "reference", "grid_id",
        "component_datum", "component_label", "fit_ok", "mask_semantics", "scientific_readiness",
        "scientific_acceptance", "application_mode"])
    for epoch in bundle["epochs"]:
        valid = bool(epoch["valid"])
        sigma = epoch.get("standard_deviation_mm")
        writer.writerow([product["job_id"], product["directory"], spatial.get("point_id", ""),
            spatial.get("row", ""), spatial.get("column", ""), spatial.get("x_m", ""), spatial.get("y_m", ""),
            spatial.get("latitude_deg", ""), spatial.get("longitude_deg", ""), epoch["date_label"],
            bundle["time"]["axis_time_basis"], epoch.get("acquisition_time_utc") or "",
            epoch.get("displacement_mm") if valid else "",
            sigma if uncertainty["availability"] == "AVAILABLE" and sigma is not None and valid else "",
                "VALID" if valid else "EXCLUDED", measurement["displacement_positive"],
            json.dumps(bundle["spatial_reference"], ensure_ascii=False, sort_keys=True),
            bundle["grid"]["grid_id"], metadata["component_datum"], metadata["component_label"],
            "TRUE" if metadata["fit_ok"] else "FALSE",
            json.dumps(metadata["mask_semantics"], ensure_ascii=False, sort_keys=True),
            bundle["scientific_readiness"], "TRUE" if bundle["scientific_acceptance"] else "FALSE",
            "alpha_testing"])
    return output.getvalue().encode("utf-8-sig")


def _xlsx_column(index):
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _xlsx_cell(reference, value):
    if value is None:
        return f'<c r={quoteattr(reference)}/>'
    if isinstance(value, bool):
        return f'<c r={quoteattr(reference)} t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, int):
        return f'<c r={quoteattr(reference)}><v>{value}</v></c>'
    if isinstance(value, float):
        return f'<c r={quoteattr(reference)}><v>{value if math.isfinite(value) else ""}</v></c>'
    text = str(value)
    text = "".join(character for character in text if character in "\t\n\r" or ord(character) >= 32)
    return f'<c r={quoteattr(reference)} t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>'


def _xlsx_sheet(rows):
    encoded_rows = []
    for row_number, row in enumerate(rows, start=1):
        cells = "".join(_xlsx_cell(f"{_xlsx_column(column)}{row_number}", value)
                        for column, value in enumerate(row, start=1))
        encoded_rows.append(f'<row r="{row_number}">{cells}</row>')
    body = "".join(encoded_rows)
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{body}</sheetData></worksheet>').encode("utf-8")


def encode_xlsx(bundle):
    """Build a real, typed XLSX workbook for one immutable observation bundle."""
    encode_json(bundle)  # Reject a stale or modified snapshot before packaging it.
    product = bundle["product"]
    spatial = bundle["spatial"]
    measurement = bundle["measurement"]
    velocity_uncertainty = measurement.get("velocity_uncertainty") or {}
    valid_epochs = [item for item in bundle["epochs"]
                    if item.get("valid") and isinstance(item.get("displacement_mm"), (int, float))
                    and math.isfinite(item["displacement_mm"])]
    delta = (valid_epochs[-1]["displacement_mm"] - valid_epochs[0]["displacement_mm"]
             if len(valid_epochs) >= 2 else None)
    point_headers = ["job_id", "product_index", "product_kind", "point_id", "row", "column",
                     "x_m", "y_m", "latitude_deg", "longitude_deg", "displacement_change_mm",
                     "velocity_mm_year", "velocity_standard_error_mm_year",
                     "velocity_uncertainty_scope", "component_datum", "component_label",
                     "los_positive", "reference", "scientific_readiness", "scientific_acceptance",
                     "bundle_sha256", "application_mode"]
    point_row = [product["job_id"], product["product_index"], product["kind"],
                 spatial.get("point_id"), spatial.get("row"), spatial.get("column"),
                 spatial.get("x_m"), spatial.get("y_m"), spatial.get("latitude_deg"),
                 spatial.get("longitude_deg"), delta, measurement.get("velocity_mm_year"),
                 velocity_uncertainty.get("value_mm_year"), velocity_uncertainty.get("scope"),
                 bundle["metadata"].get("component_datum"), bundle["metadata"].get("component_label"),
                 measurement.get("displacement_positive"),
                 canonical_json_bytes(bundle.get("spatial_reference")).decode("utf-8"),
                 bundle["scientific_readiness"], bool(bundle["scientific_acceptance"]),
                 bundle["bundle_sha256"], "alpha_testing"]
    series_rows = [["date_label", "acquisition_time_utc", "displacement_mm",
                    "standard_deviation_mm", "valid"]]
    for epoch in bundle["epochs"]:
        valid = bool(epoch.get("valid"))
        series_rows.append([epoch.get("date_label"), epoch.get("acquisition_time_utc"),
                            epoch.get("displacement_mm") if valid else None,
                            epoch.get("standard_deviation_mm") if valid else None, valid])
    metadata_rows = [["field", "value"]]
    metadata = {"schema_version": bundle["schema_version"], "bundle_sha256": bundle["bundle_sha256"],
                "export_scope": "selected_point", "product": bundle["product"],
                "selection": bundle["selection"], "processing": bundle["processing"],
                "time": bundle["time"], "spatial": bundle["spatial"],
                "spatial_reference": bundle["spatial_reference"], "measurement": bundle["measurement"],
                "geometry_time_contract": bundle["geometry_time_contract"],
                "grid": bundle["grid"], "metadata": bundle["metadata"],
                "artifacts": bundle["artifacts"],
                "scientific_readiness": bundle["scientific_readiness"],
                "scientific_acceptance": bundle["scientific_acceptance"],
                "application_mode": "alpha_testing"}
    metadata_rows.extend([[key, canonical_json_bytes(value).decode("utf-8")]
                          for key, value in metadata.items()])
    sheets = [("Точки", [point_headers, point_row]), ("Часові ряди", series_rows), ("Метадані", metadata_rows)]
    workbook = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                + "".join(f'<sheet name={quoteattr(name)} sheetId="{index}" r:id="rId{index}"/>'
                           for index, (name, _) in enumerate(sheets, start=1))
                + '</sheets></workbook>').encode("utf-8")
    rels = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{index}" '
                       'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                       f'Target="worksheets/sheet{index}.xml"/>'
                       for index in range(1, len(sheets) + 1))
            + '</Relationships>').encode("utf-8")
    content_types = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                     + "".join(f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
                                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                                for index in range(1, len(sheets) + 1))
                     + '</Types>').encode("utf-8")
    root_rels = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                 '</Relationships>').encode("utf-8")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", rels)
        for index, (_, rows) in enumerate(sheets, start=1):
            archive.writestr(f"xl/worksheets/sheet{index}.xml", _xlsx_sheet(rows))
    return output.getvalue()


def encode_hdf5(bundle):
    """Store the canonical bundle and typed series in a bounded HDF5 view."""
    import h5py
    import numpy as np

    encoded = encode_json(bundle)
    epochs = bundle["epochs"]
    measurement = bundle["measurement"]
    uncertainty = measurement["displacement_uncertainty"]
    stream = io.BytesIO()
    with h5py.File(stream, "w") as handle:
        handle.attrs["schema_version"] = bundle["schema_version"]
        handle.attrs["bundle_sha256"] = bundle["bundle_sha256"]
        handle.attrs["scientific_readiness"] = bundle["scientific_readiness"]
        handle.attrs["scientific_acceptance"] = bool(bundle["scientific_acceptance"])
        handle.attrs["job_id"] = bundle["product"]["job_id"]
        handle.attrs["product_directory"] = bundle["product"]["directory"]
        handle.attrs["product_kind"] = bundle["product"]["kind"]
        handle.attrs["grid_id"] = bundle["grid"]["grid_id"]
        handle.attrs["displacement_uncertainty_availability"] = uncertainty["availability"]
        handle.attrs["displacement_uncertainty_scope"] = uncertainty["scope"]
        handle.attrs["displacement_covariance_availability"] = uncertainty["covariance_availability"]
        handle.create_dataset("canonical_json_utf8", data=np.frombuffer(encoded, dtype=np.uint8),
                              compression="gzip", compression_opts=4, shuffle=True)
        spatial = bundle["spatial"]
        spatial_group = handle.create_group("spatial")
        for key in ("point_id", "row", "column", "x_m", "y_m", "latitude_deg", "longitude_deg"):
            value = spatial.get(key)
            if value is not None:
                spatial_group.attrs[key] = str(value) if key == "point_id" else value
        spatial_group.attrs["los_geometry_json"] = canonical_json_bytes(
            {"contract": spatial["los_geometry_contract"], "sampled_fields": spatial["los_geometry"]}
        ).decode("utf-8")
        spatial_group.attrs["spatial_reference_json"] = canonical_json_bytes(
            bundle["spatial_reference"]
        ).decode("utf-8")
        metadata_group = handle.create_group("metadata")
        metadata_group.attrs["component_datum"] = bundle["metadata"]["component_datum"]
        metadata_group.attrs["component_label"] = str(bundle["metadata"]["component_label"])
        metadata_group.attrs["fit_ok"] = bool(bundle["metadata"]["fit_ok"])
        time_group = handle.create_group("time")
        string_type = h5py.string_dtype(encoding="utf-8")
        time_group.create_dataset("date_label", data=np.asarray(
            [epoch["date_label"] for epoch in epochs], dtype=object), dtype=string_type)
        time_group.create_dataset("acquisition_time_utc", data=np.asarray(
            [epoch.get("acquisition_time_utc") or "" for epoch in epochs], dtype=object), dtype=string_type)
        time_group.attrs["axis_time_basis"] = bundle["time"]["axis_time_basis"]
        values = np.asarray([np.nan if epoch.get("displacement_mm") is None else epoch["displacement_mm"]
                             for epoch in epochs], dtype=np.float64)
        handle.create_dataset("displacement_mm", data=values)
        handle.create_dataset("valid", data=np.asarray([epoch["valid"] for epoch in epochs], dtype=np.bool_))
        if uncertainty["availability"] == "AVAILABLE":
            values = np.asarray([np.nan if epoch.get("standard_deviation_mm") is None
                                 else epoch["standard_deviation_mm"] for epoch in epochs], dtype=np.float64)
            dataset = handle.create_dataset("displacement_standard_deviation_mm", data=values)
            dataset.attrs["scope"] = uncertainty["scope"]
        covariance = uncertainty.get("covariance_mm2")
        if uncertainty.get("covariance_availability") == "AVAILABLE" and covariance is not None:
            dataset = handle.create_dataset("displacement_covariance_mm2", data=np.asarray(covariance, dtype=np.float64),
                                            compression="gzip", compression_opts=4, shuffle=True)
            dataset.attrs["scope"] = uncertainty["covariance_scope"]
        if measurement.get("velocity_mm_year") is not None:
            handle.attrs["velocity_mm_year"] = measurement["velocity_mm_year"]
        velocity_uncertainty = measurement.get("velocity_uncertainty")
        if isinstance(velocity_uncertainty, dict):
            handle.attrs["velocity_uncertainty_availability"] = velocity_uncertainty["availability"]
            if velocity_uncertainty.get("value_mm_year") is not None:
                handle.attrs["velocity_standard_error_mm_year"] = velocity_uncertainty["value_mm_year"]
            handle.attrs["velocity_uncertainty_scope"] = velocity_uncertainty["scope"]
    return stream.getvalue()
