"""Fetch three bounded IGN fiches selected from the Paris WFS inventory."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "work/paris-validation/fiches"
FILES = {
    "geodesic-7505602-01.pdf": "https://data.geopf.fr/annexes/geodesie/pt-rsgf-175322.pdf",
    "geodesic-7505602-02.pdf": "https://data.geopf.fr/annexes/geodesie/pt-rsgf-175323.pdf",
    "level-benchmark-301634.pdf": "https://data.geopf.fr/annexes/geodesie/pt-nivf-301634.pdf",
}
MAX_PDF_BYTES = 2 * 1024 * 1024


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if any((OUT / name).exists() for name in FILES):
        raise SystemExit("Refusing to overwrite an existing IGN fiche")
    receipts = []
    with httpx.Client(timeout=httpx.Timeout(30, connect=10), follow_redirects=False) as client:
        for name, url in FILES.items():
            response = client.get(url)
            response.raise_for_status()
            body = response.content
            content_type = response.headers.get("content-type", "").lower()
            if "application/pdf" not in content_type or not body.startswith(b"%PDF-"):
                raise SystemExit(f"{name} was not a PDF")
            if len(body) > MAX_PDF_BYTES:
                raise SystemExit(f"{name} exceeded the 2 MiB cap")
            path = OUT / name
            path.write_bytes(body)
            receipts.append({"file": name, "source_url": url, "bytes": len(body),
                             "sha256": hashlib.sha256(body).hexdigest(),
                             "content_type": content_type})
    (OUT / "receipts.json").write_text(json.dumps({"requests": len(FILES), "receipts": receipts},
                                                    ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
    print(json.dumps(receipts, ensure_ascii=False))


if __name__ == "__main__":
    main()
