from __future__ import annotations
import hashlib, json, netrc, os, sys, time
from datetime import datetime, timezone
from pathlib import Path
import asf_search as asf

URL = "https://datapool.asf.alaska.edu/SLC/SA/S1A_IW_SLC__1SDV_20240117T051423_20240117T051450_052142_064D72_B2F4.zip"
PRODUCT = "S1A_IW_SLC__1SDV_20240117T051423_20240117T051450_052142_064D72_B2F4"
EXPECTED_SIZE = 8_282_449_182
EXPECTED_MD5 = "ee14a5268f442477ba329e9a47305fe0"
DEST_DIR = Path(r"C:\Users\Юрченко Микола\Downloads\insar_monitor_codex_handoff\validation_data\snap-parent-20240117-052142")
DEST = DEST_DIR / f"{PRODUCT}.zip"
PART = DEST.with_suffix(".zip.part")
RECEIPT = DEST_DIR / "download_receipt.json"

if DEST.exists() or PART.exists():
    raise SystemExit("Destination or partial download already exists; refusing to overwrite.")
auth = netrc.netrc().authenticators("urs.earthdata.nasa.gov")
if not (auth and auth[0] and auth[2]):
    raise SystemExit("Earthdata profile is incomplete; no download started.")
session = asf.ASFSession()
session.auth_with_creds(auth[0], auth[2])
response = session.get(URL, stream=True, allow_redirects=True, timeout=(60, 180))
if response.status_code != 200:
    status, content_type = response.status_code, response.headers.get("Content-Type")
    response.close()
    raise SystemExit(f"ASF download refused before body read: HTTP {status}, content type {content_type!r}.")
length = response.headers.get("Content-Length")
if length is None or int(length) != EXPECTED_SIZE:
    response.close()
    raise SystemExit(f"Unexpected ASF Content-Length: {length!r}; expected {EXPECTED_SIZE}.")
DEST_DIR.mkdir(parents=True, exist_ok=True)
md5, sha256 = hashlib.md5(usedforsecurity=False), hashlib.sha256()
total = 0
started = last_report = time.monotonic()
last_bytes = 0
with PART.open("xb") as f:
    for block in response.iter_content(chunk_size=8 * 1024 * 1024):
        if not block:
            continue
        f.write(block)
        md5.update(block)
        sha256.update(block)
        total += len(block)
        now = time.monotonic()
        if now - last_report >= 30:
            elapsed = now - last_report
            speed = (total - last_bytes) / elapsed / (1024 * 1024)
            print(json.dumps({"downloaded_bytes": total, "expected_bytes": EXPECTED_SIZE,
                              "percent": round(total * 100 / EXPECTED_SIZE, 2),
                              "average_mib_s_since_last_update": round(speed, 2),
                              "elapsed_seconds": round(now - started, 1)}), flush=True)
            last_report, last_bytes = now, total
response.close()
if total != EXPECTED_SIZE:
    raise SystemExit(f"Truncated or oversized ASF archive: received {total}; expected {EXPECTED_SIZE}. Kept {PART}.")
if md5.hexdigest().lower() != EXPECTED_MD5:
    raise SystemExit(f"ASF metadata MD5 mismatch: {md5.hexdigest()}. Kept {PART}.")
os.replace(PART, DEST)
receipt = {
    "schema_version": "snap-parent-slc-download/1",
    "downloaded_utc": datetime.now(timezone.utc).isoformat(),
    "product": PRODUCT,
    "canonical_source": URL,
    "path": str(DEST),
    "content_length_bytes": EXPECTED_SIZE,
    "actual_bytes": total,
    "catalogue_md5": EXPECTED_MD5,
    "computed_md5": md5.hexdigest(),
    "sha256": sha256.hexdigest(),
    "status": "DOWNLOADED_HASH_VERIFIED",
}
RECEIPT.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
print(json.dumps(receipt, indent=2), flush=True)
