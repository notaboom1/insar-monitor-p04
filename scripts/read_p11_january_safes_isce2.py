"""Read January SAFE XML, manifest and retained precise orbit metadata with ISCE2."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path


def refuse_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.bind"}:
        raise RuntimeError("Metadata-only ISCE2 read cannot access the network")


sys.addaudithook(refuse_network)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    if len(sys.argv) != 4:
        raise SystemExit("usage: read_p11_january_safes_isce2.py SAFE_ROOT ORBIT_ROOT REPORT")
    safe_root, orbit_root, report_path = map(Path, sys.argv[1:])
    acquisition = json.loads((safe_root.parent / "p11-metadata-acquisition-20261012.json").read_text())
    orbit_by_id = {int(item["absolute_orbit"]): item for item in acquisition["orbits"]}

    from isceobj.Sensor.Sentinel1 import Sentinel1

    safes = sorted(safe_root.glob("*/*.SAFE"))
    entries = []
    errors = []
    for safe in safes:
        match = re.search(r"_(\d{6})_", safe.name)
        if not match:
            errors.append({"safe": safe.name, "error": "Could not read absolute orbit from SAFE name"})
            continue
        orbit = orbit_by_id.get(int(match.group(1)))
        if not orbit:
            errors.append({"safe": safe.name, "error": "No retained precise orbit for SAFE orbit"})
            continue
        orbit_path = orbit_root / orbit["filename"].removesuffix(".zip")
        manifest = safe / "manifest.safe"
        annotations = sorted((safe / "annotation").glob("*.xml"))
        measurements = sorted((safe / "measurement").glob("*.tiff"))
        if len(annotations) != 1 or not manifest.is_file() or not orbit_path.is_file() or len(measurements) != 1:
            errors.append({"safe": safe.name, "error": "Expected manifest, orbit and one multi-burst annotation XML file",
                           "annotation_count": len(annotations), "manifest_present": manifest.is_file(),
                           "orbit_present": orbit_path.is_file(), "measurement_path_count": len(measurements)})
            continue
        for annotation in annotations:
            reader = Sentinel1()
            reader.safe = str(safe)
            reader.xml = str(annotation)
            reader.tiff = str(measurements[0])  # Path only; parse() does not open the measurement TIFF.
            reader.orbitFile = str(orbit_path)
            try:
                reader.parse()
                entries.append({
                    "safe": safe.name,
                    "annotation": annotation.name,
                    "annotation_sha256": sha256(annotation),
                    "manifest_sha256": sha256(manifest),
                    "orbit_file": orbit_path.name,
                    "orbit_sha256": sha256(orbit_path),
                    "status": "ISCE2_SAFE_ANNOTATION_MANIFEST_ORBIT_METADATA_PARSED",
                })
            except Exception as exc:  # retain per-file diagnostics, continue through the bounded local set
                errors.append({"safe": safe.name, "annotation": annotation.name,
                               "error_type": type(exc).__name__, "error": str(exc).splitlines()[0][:300]})

    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "ISCE2_ALL_JANUARY_SAFE_METADATA_PARSED" if len(safes) == 11 and len(entries) == 11 and not errors else "ISCE2_JANUARY_SAFE_METADATA_PARTIAL",
        "scientific_readiness": "NOT_VALIDATED",
        "runtime": {"python": sys.version.split()[0], "reader": "isceobj.Sensor.Sentinel1.Sentinel1.parse"},
        "execution_boundary": {"safe_count": len(safes), "annotations_parsed": len(entries),
                               "orbit_files_used": len({entry["orbit_file"] for entry in entries}),
                               "measurement_tiff_opened": False, "sar_pixel_samples_read": 0,
                               "stackSentinel_executed": False, "network_requests": 0,
                               "full_stack_executed": False},
        "inputs": entries,
        "errors": errors,
        "limitations": ["This checks ISCE2 parsing of SAFE annotation, manifest and retained precise orbit metadata only.",
                        "It does not open measurement TIFFs, run TOPS processing, form interferograms, or validate AOI coverage, phase/ESD or deformation."],
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "safes": len(safes),
                      "annotations": len(entries), "errors": len(errors),
                      "report": str(report_path)}, ensure_ascii=False))
    return 0 if report["status"] == "ISCE2_ALL_JANUARY_SAFE_METADATA_PARSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
