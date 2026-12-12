from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import asf_search
from asf_search.download.download import strip_auth_if_aws

REPO = Path(__file__).resolve().parents[2]
PRODUCTS = (
    "S1B_IW_SLC__1SDV_20191208T163422_20191208T163449_019276_024651_E2F6",
    "S1B_IW_SLC__1SDV_20191220T163421_20191220T163448_019451_024BE6_79C7",
)
CHUNK_BYTES = 64 * 1024 * 1024
RETRIES_PER_RANGE = 4
EXPECTED_SUFFIXES = (".zip", ".iso.xml")


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download_product(session, product, destination: Path) -> dict:
    name = product.properties.get("fileName")
    url = product.properties.get("url")
    total = product.properties.get("bytes")
    expected_md5 = product.properties.get("md5sum")
    if (not isinstance(name, str) or not isinstance(url, str)
            or type(total) is not int or total <= 0
            or not isinstance(expected_md5, str)
            or not re.fullmatch(r"[0-9a-f]{32}", expected_md5)):
        raise RuntimeError("ASF product metadata is incomplete")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "datapool.asf.alaska.edu":
        raise RuntimeError("ASF returned a noncanonical download host")
    final = destination / name
    part = destination / (name + ".part")
    if final.exists():
        actual_md5 = md5_file(final)
        if final.stat().st_size == total and actual_md5 == expected_md5:
            return {"file": name, "bytes": total, "md5": actual_md5,
                    "md5_verified": True, "resumed_or_cached": True}
        raise RuntimeError("Existing final file does not match ASF size/MD5")

    retries = 0
    last_report = -1
    while (part.stat().st_size if part.exists() else 0) < total:
        start = part.stat().st_size if part.exists() else 0
        end = min(start + CHUNK_BYTES - 1, total - 1)
        headers = {"Range": f"bytes={start}-{end}"}
        try:
            response = session.get(
                url,
                headers=headers,
                stream=True,
                allow_redirects=True,
                hooks={"response": strip_auth_if_aws},
                timeout=(20, 120),
            )
            if response.status_code != 206:
                response.close()
                raise RuntimeError(f"ASF range returned HTTP {response.status_code}")
            expected_range = f"bytes {start}-{end}/{total}"
            if response.headers.get("Content-Range") != expected_range:
                response.close()
                raise RuntimeError("ASF Content-Range did not match requested bytes")
            expected_length = end - start + 1
            content_length = response.headers.get("Content-Length")
            if content_length is not None and int(content_length) != expected_length:
                response.close()
                raise RuntimeError("ASF Content-Length did not match requested range")
            destination.mkdir(parents=True, exist_ok=True)
            received = 0
            mode = "ab" if start else "wb"
            with part.open(mode) as stream:
                for block in response.iter_content(chunk_size=1024 * 1024):
                    if not block:
                        continue
                    received += len(block)
                    if received > expected_length:
                        raise RuntimeError("ASF sent more bytes than the requested range")
                    stream.write(block)
            response.close()
            if received != expected_length:
                raise RuntimeError("ASF range ended before all requested bytes arrived")
            retries = 0
            position = end + 1
            progress_mark = position // (256 * 1024 * 1024)
            if progress_mark > last_report or position == total:
                print(f"PROGRESS {name} {position}/{total}", flush=True)
                last_report = progress_mark
        except Exception as exc:
            retries += 1
            if retries > RETRIES_PER_RANGE:
                raise RuntimeError(f"Range transfer failed for {name} at byte {start}; {type(exc).__name__}") from None
            time.sleep(min(2 ** (retries - 1), 8))
    if part.stat().st_size != total:
        raise RuntimeError("Downloaded byte count differs from ASF metadata")
    actual_md5 = md5_file(part)
    if actual_md5 != expected_md5:
        raise RuntimeError(f"MD5 mismatch for {name}; retained partial file for audit")
    part.replace(final)
    return {"file": name, "bytes": total, "md5": actual_md5,
            "md5_verified": True, "resumed_or_cached": False}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    sys.path.insert(0, str(REPO / "src"))
    from insar_monitor.transfer import Credentials

    credentials = Credentials.from_environment()
    if not credentials.username or not credentials.password:
        raise RuntimeError("Earthdata username/password credentials are unavailable")
    session = asf_search.ASFSession()
    session.trust_env = False
    session.auth_with_creds(credentials.username, credentials.password)
    results = asf_search.search(granule_list=list(PRODUCTS))
    expected_names = {f"{product}{suffix}" for product in PRODUCTS for suffix in EXPECTED_SUFFIXES}
    products_by_name = {product.properties.get("fileName"): product for product in results}
    if len(products_by_name) != 4 or set(products_by_name) != expected_names:
        raise RuntimeError("ASF search did not return the exact two SAFE ZIPs and metadata sidecars")

    report = {
        "schema": "katowice-asf-safe-download/1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "provider": "ASF DAAC",
        "product_ids": list(PRODUCTS),
        "asf_search_version": getattr(asf_search, "__version__", "unknown"),
        "credentials_mode": credentials.mode,
        "destination": str(output_dir),
        "files": [],
    }
    for name in sorted(expected_names):
        report["files"].append(download_product(session, products_by_name[name], output_dir))
    report_path = output_dir / "download_receipt.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"DOWNLOAD_COMPLETE {report_path}", flush=True)
    session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())