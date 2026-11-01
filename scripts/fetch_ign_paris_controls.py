"""Fetch a tightly bounded pair of public IGN WFS control layers for Paris."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "work/paris-validation/ign-controls.json"
BASE = "https://data.geopf.fr/wfs/ows"
BBOX = "2.3100,48.8350,2.3900,48.8800,urn:ogc:def:crs:OGC:1.3:CRS84"
LAYERS = ("IGNF_GEODESIE:point-rbf", "IGNF_GEODESIE:rn")
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


def main() -> None:
    if OUT.exists():
        raise SystemExit(f"Refusing to overwrite {OUT}")
    layers = []
    with httpx.Client(timeout=httpx.Timeout(30, connect=10), follow_redirects=False) as client:
        for layer in LAYERS:
            response = client.get(BASE, params={
                "service": "WFS",
                "version": "2.0.0",
                "request": "GetFeature",
                "typeNames": layer,
                "outputFormat": "application/json",
                "srsName": "urn:ogc:def:crs:OGC:1.3:CRS84",
                "bbox": BBOX,
                "count": "1000",
            })
            response.raise_for_status()
            body = response.content
            if len(body) > MAX_RESPONSE_BYTES:
                raise SystemExit(f"{layer} exceeded the 4 MiB response cap")
            if "json" not in response.headers.get("content-type", "").lower():
                raise SystemExit(f"{layer} returned a non-JSON response")
            document = response.json()
            if not isinstance(document, dict) or not isinstance(document.get("features"), list):
                raise SystemExit(f"{layer} response is not a GeoJSON FeatureCollection")
            layers.append({
                "layer": layer,
                "request_url": str(response.request.url),
                "response_content_type": response.headers.get("content-type"),
                "response_bytes": len(body),
                "response_sha256": hashlib.sha256(body).hexdigest(),
                "feature_count": len(document["features"]),
                "geojson": document,
            })
    payload = {
        "source": "IGN Geoplateforme WFS, dataset GEODESIE ET NIVELLEMENT",
        "status": "ACQUIRED_BOUNDED_PUBLIC_REFERENCE_DATA",
        "requests": len(LAYERS),
        "bounds": {"bbox_crs84": BBOX, "max_response_bytes_per_layer": MAX_RESPONSE_BYTES,
                   "max_features_per_layer": 1000},
        "layers": layers,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": payload["status"], "requests": payload["requests"],
                      "layers": [{"layer": x["layer"], "feature_count": x["feature_count"],
                                  "response_bytes": x["response_bytes"]} for x in layers]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
