"""Inspect ASF parent-SLC ZIP indexes using HTTP byte ranges only.

This preflight never opens a measurement TIFF member. It records ZIP member
compression and sizes so a later exact sample comparison can avoid retrieving
whole parent SLC products.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


MAX_RANGE_REQUEST_BYTES = 16 * 1024 * 1024
MAX_TOTAL_RANGE_BYTES = 48 * 1024 * 1024


class ProbeError(RuntimeError):
    pass


def range_bytes(content_range: str | None) -> int | None:
    if not content_range:
        return None
    match = re.fullmatch(r"bytes\s+(\d+)-(\d+)/(?:\d+|\*)", content_range.strip(), re.I)
    if not match:
        return None
    start, end = map(int, match.groups())
    return end - start + 1 if end >= start else None


def requested_range_bytes(header: str) -> int | None:
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip(), re.I)
    if not match:
        return None
    start, end = match.groups()
    if not start:
        return int(end) if end else None
    if not end:
        return None
    lower, upper = int(start), int(end)
    return upper - lower + 1 if upper >= lower else None


def build_session(token: str):
    try:
        import asf_search as asf
    except ImportError as exc:
        raise ProbeError("The selected Python environment lacks asf_search.") from exc

    class AuditedSession(asf.ASFSession):
        def __init__(self):
            super().__init__()
            self.range_requests: list[dict[str, Any]] = []
            self.requested_bytes = 0
            self.response_bytes_total = 0

        def get(self, url, *args, **kwargs):
            headers = kwargs.get("headers") or {}
            requested_range = headers.get("Range") or headers.get("range")
            if not requested_range:
                raise ProbeError("Safety stop: refusing an un-ranged GET request.")
            requested_bytes = requested_range_bytes(requested_range)
            if (
                requested_bytes is None
                or requested_bytes > MAX_RANGE_REQUEST_BYTES
                or self.requested_bytes + requested_bytes > MAX_TOTAL_RANGE_BYTES
            ):
                raise ProbeError(
                    "Safety stop: ZIP-index requests exceed the 16 MiB per-range "
                    "or 48 MiB total probe limit."
                )
            self.requested_bytes += requested_bytes
            response = super().get(url, *args, **kwargs)
            response_bytes = range_bytes(response.headers.get("Content-Range"))
            content_length = response.headers.get("Content-Length")
            try:
                declared_content_length = int(content_length) if content_length is not None else None
            except ValueError:
                declared_content_length = None
            self.range_requests.append(
                {
                    "requested_range": requested_range,
                    "status_code": response.status_code,
                    "content_range": response.headers.get("Content-Range"),
                    "response_bytes": response_bytes,
                    "content_length": declared_content_length,
                    "range_honored": response.status_code == 206 and response_bytes is not None,
                }
            )
            if (
                response.status_code != 206
                or response_bytes is None
                or response_bytes > requested_bytes
                or self.response_bytes_total + response_bytes > MAX_TOTAL_RANGE_BYTES
                or (
                    declared_content_length is not None
                    and declared_content_length > requested_bytes
                )
            ):
                response.close()
                raise ProbeError(
                    "Safety stop: ASF did not honor the requested byte range or "
                    "the response exceeded the 16 MiB per-range or 48 MiB total "
                    "probe limit; no measurement data was requested."
                )
            self.response_bytes_total += response_bytes
            return response

    session = AuditedSession()
    try:
        session.auth_with_token(token)
    except Exception as exc:
        raise ProbeError(f"Earthdata token authentication failed ({type(exc).__name__}).") from None
    return session


def inspect_archive(archive: zipfile.ZipFile, product: dict[str, Any], session) -> dict[str, Any]:
    names = archive.infolist()
    lowered = [(item, item.filename.lower().replace("\\", "/")) for item in names]
    measurement = [
        item
        for item, name in lowered
        if "/measurement/" in f"/{name.lstrip('/')}"
        and "iw2" in name
        and "vv" in name
        and name.endswith((".tif", ".tiff"))
    ]
    if len(measurement) != 1:
        measurement_tiffs = [
            item.filename
            for item, name in lowered
            if "/measurement/" in f"/{name.lstrip('/')}"
            and name.endswith((".tif", ".tiff"))
        ]
        raise ProbeError(
            f"Expected one IW2/VV measurement TIFF in {product['parent_granule_id']}; "
            f"found {len(measurement)}. Measurement TIFF members in ZIP index: "
            f"{json.dumps(measurement_tiffs[:20])}"
        )
    annotations = [
        item.filename
        for item, name in lowered
        if "/annotation/" in f"/{name.lstrip('/')}"
        and name.endswith(".xml")
        and "/calibration/" not in name
        and "/noise/" not in name
        and "iw2-slc-vv" in name
    ]
    info = measurement[0]
    return {
        "parent_granule_id": product["parent_granule_id"],
        "catalogue_archive_size_bytes": product["archive_size_bytes_from_catalogue"],
        "selected_measurement_member": {
            "name": info.filename,
            "compression": {
                zipfile.ZIP_STORED: "ZIP_STORED",
                zipfile.ZIP_DEFLATED: "ZIP_DEFLATED",
                zipfile.ZIP_BZIP2: "ZIP_BZIP2",
                zipfile.ZIP_LZMA: "ZIP_LZMA",
            }.get(info.compress_type, f"UNKNOWN_{info.compress_type}"),
            "compression_method_id": info.compress_type,
            "compressed_size_bytes": info.compress_size,
            "uncompressed_size_bytes": info.file_size,
            "header_offset": info.header_offset,
        },
        "annotation_member_names": annotations,
        "annotation_member_count": len(annotations),
        "source_bursts": [
            {
                "file_name": burst["file_name"],
                "exists_locally": Path(burst["path"]).is_file(),
                "local_bytes": burst["bytes"],
                "time_utc": burst["time_utc"],
            }
            for burst in product["source_bursts"]
        ],
        "range_requests_so_far": len(session.range_requests),
        "range_bytes_returned_so_far": sum(
            request["response_bytes"] or 0 for request in session.range_requests
        ),
    }


def run(inputs_path: Path, output_path: Path) -> dict[str, Any]:
    if output_path.exists():
        raise ProbeError(f"Refusing to overwrite existing report: {output_path}")
    inputs = json.loads(inputs_path.read_text(encoding="utf-8"))
    if inputs.get("schema_version") != "parent-slcs-range-probe-inputs-v1":
        raise ProbeError("Unexpected probe-input schema version.")
    for product in inputs.get("products", []):
        parsed_url = urlparse(product.get("url", ""))
        if parsed_url.scheme != "https" or parsed_url.hostname != "datapool.asf.alaska.edu":
            raise ProbeError("Probe inputs contain a non-ASF or non-HTTPS archive URL.")
        for burst in product.get("source_bursts", []):
            if not Path(burst["path"]).is_file():
                raise ProbeError(f"Required local burst TIFF is missing: {burst['file_name']}")
    token = os.environ.get("EARTHDATA_TOKEN", "").strip()
    if not token:
        raise ProbeError(
            "EARTHDATA_TOKEN is not set in this shell. Run the wrapper in the "
            "PowerShell session where the token is already configured; do not paste it into a command."
        )

    logging.disable(logging.CRITICAL)
    session = build_session(token)
    products = []
    for product in inputs["products"]:
        try:
            from remotezip import RemoteZip
        except ImportError as exc:
            raise ProbeError("The selected Python environment lacks remotezip.") from exc
        try:
            with RemoteZip(
                product["url"],
                session=session,
                initial_buffer_size=64 * 1024,
            ) as archive:
                products.append(inspect_archive(archive, product, session))
        except ProbeError:
            raise
        except Exception as exc:
            raise ProbeError(
                f"Range-only ZIP index inspection failed for "
                f"{product['parent_granule_id']} ({type(exc).__name__})."
            ) from None

    total_range_bytes = sum(request["response_bytes"] or 0 for request in session.range_requests)
    return {
        "schema_version": "parent-slcs-range-probe-v1",
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "ZIP_INDEX_INSPECTED_WITH_RANGE_REQUESTS_ONLY",
        "measurement_tiff_payload_read": False,
        "range_requests": session.range_requests,
        "range_request_count": len(session.range_requests),
        "range_response_bytes_total": total_range_bytes,
        "products": products,
        "note": (
            "This preflight reads ZIP directory metadata only; it does not open or "
            "download any parent measurement TIFF."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = run(args.inputs, args.output)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    except ProbeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Probe failed safely ({type(exc).__name__}); no token was displayed.", file=sys.stderr)
        return 1
    print(f"Status: {report['status']}")
    print(f"Range requests: {report['range_request_count']}")
    print(f"ZIP index bytes: {report['range_response_bytes_total']}")
    print(f"Measurement TIFF payload read: {report['measurement_tiff_payload_read']}")
    print(f"Report: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
