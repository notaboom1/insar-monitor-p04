"""Inspect two public CDSE burst records for one Paris pair; no payload access."""
from __future__ import annotations

import json
from pathlib import Path

from insar_monitor.download_config import DownloadSettings
from insar_monitor.providers.cdse import CDSE_BURSTS_URL, CdseClient


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "work/paris-validation/cdse-pair-metadata-2021-01-09-2021-01-21.json"
BURST_IDS = (
    "a5a7db52-7ed3-444d-bb82-d5c15d0f4c0b",  # 2021-01-09 S1A, descending 110, IW2 VV
    "12bb4287-dac6-47fe-adc0-b56591d4a466",  # 2021-01-21 S1A, descending 110, IW2 VV
)
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


def main() -> None:
    if OUT.exists():
        raise SystemExit(f"Refusing to overwrite {OUT}")
    client = CdseClient(settings=DownloadSettings(max_requests=2), max_response_bytes=MAX_RESPONSE_BYTES)
    records = []
    try:
        for burst_id in BURST_IDS:
            record = client._get_json(f"{CDSE_BURSTS_URL}({burst_id})")
            records.append({"requested_id": burst_id, "record": record})
    finally:
        client.close()
    report = {
        "status": "PAIR_METADATA_RETRIEVED_NO_PAYLOAD",
        "requests": client.request_count,
        "bounds": {"max_requests": 2, "max_response_bytes_each": MAX_RESPONSE_BYTES},
        "records": records,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    summary = [{"requested_id": item["requested_id"], "name": item["record"].get("Name"),
                "parent": item["record"].get("ParentProductName"),
                "platform": item["record"].get("PlatformSerialIdentifier"),
                "relative_orbit": item["record"].get("RelativeOrbitNumber"),
                "burst": item["record"].get("BurstId"),
                "keys": sorted(item["record"])} for item in records]
    print(json.dumps({"status": report["status"], "requests": client.request_count,
                      "records": summary}, ensure_ascii=False))


if __name__ == "__main__":
    main()
