"""Bounded public ESA orbit provenance check; no radar or credentials."""
import hashlib
import argparse
import bisect
import io
import json
import re
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin
from uuid import uuid4

import httpx
from defusedxml import ElementTree as ET

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor.provenance import atomic_json

base = "https://step.esa.int/auxdata/orbits/Sentinel-1/POEORB/"
output = repo / "work" / ("precise-orbit-provenance-" + uuid4().hex)
maximum = 8 * 1024**2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    output.mkdir(exist_ok=False)
    used = 0
    requests = 0
    started = time.monotonic()
    products = []
    def get(client, url):
        nonlocal used, requests
        if not url.startswith(base) or requests >= 8 or time.monotonic() - started >= 120:
            raise RuntimeError("Public orbit request outside bounds")
        requests += 1
        blocks = []
        with client.stream("GET", url) as response:
            response.raise_for_status()
            for block in response.iter_raw():
                used += len(block)
                if used > maximum or time.monotonic() - started >= 120:
                    raise RuntimeError("Orbit body/deadline limit exceeded")
                blocks.append(block)
        return b"".join(blocks)
    try:
        with httpx.Client(follow_redirects=False, timeout=30, headers={"Accept-Encoding": "identity"}) as client:
            for side, platform, target, month in (
                ("reference", "S1B", "20210101T154519", "2020/12"),
                ("secondary", "S1A", "20210107T154544", "2021/01"),
            ):
                index = base + platform + "/" + month + "/"
                listing = "" if args.offline else get(client, index).decode("utf-8")
                candidates = []
                for name in re.findall(r'href="([^"/]+\.EOF\.zip)"', listing):
                    match = re.fullmatch(platform + r"_OPER_AUX_POEORB_OPOD_(\d{8}T\d{6})_V(\d{8}T\d{6})_(\d{8}T\d{6})\.EOF\.zip", name)
                    if match and match[2] <= target <= match[3]:
                        candidates.append(name)
                dim = repo / "work/snap-windows-pair-20261009" / (side + "-orbit.dim")
                root = ET.parse(dim).getroot()
                md = root.find("Dataset_Sources/MDElem[@name='metadata']/MDElem[@name='Abstracted_Metadata']")
                attrs = {a.get("name"): a.text for a in md.findall("MDATTR")}
                expected = attrs["orbit_state_vector_file"]
                if args.offline:
                    label = expected.split()[-1]
                    if not re.fullmatch(platform + r"_OPER_AUX_POEORB_OPOD_\d{8}T\d{6}_V\d{8}T\d{6}_\d{8}T\d{6}\.EOF\.zip", label):
                        raise RuntimeError("Invalid retained orbit label")
                    candidates = [label]
                if not candidates:
                    raise RuntimeError("No orbit covering selected epoch in official index")
                exact = [n for n in candidates if n == expected.split()[-1] or n.removesuffix(".zip") == expected.split()[-1]]
                chosen = exact[0] if exact else sorted(candidates)[-1]
                retained = [p for p in (repo / "work").glob("precise-orbit-provenance-*/" + chosen) if p.is_file() and not p.is_symlink() and p.stat().st_size <= 2*1024**2]
                if args.offline and not retained:
                    raise RuntimeError("Offline precise orbit unavailable")
                data = retained[0].read_bytes() if retained else get(client, urljoin(index, chosen))
                (output / chosen).write_bytes(data)
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    members = archive.infolist()
                    files = [m for m in members if not m.is_dir()]
                    if not 1 <= len(files) <= 2 or any(Path(m.filename).name != chosen.removesuffix(".zip") or m.file_size > 8*1024**2 for m in files):
                        raise RuntimeError("Unexpected orbit ZIP contents: " + repr([m.filename for m in members]))
                    xml = archive.read(files[0])
                    if any(archive.read(m) != xml for m in files[1:]):
                        raise RuntimeError("Conflicting duplicate EOF entries")
                eof = ET.fromstring(xml)
                header = eof.find("Earth_Explorer_Header/Fixed_Header")
                if header.findtext("File_Type") != "AUX_POEORB":
                    raise RuntimeError("Not a precise orbit file")
                vectors = eof.findall("Data_Block/List_of_OSVs/OSV")
                if not vectors:
                    raise RuntimeError("Empty precise orbit vectors")
                lookup = {v.findtext("UTC").removeprefix("UTC="): v for v in vectors}
                dates = [datetime.fromisoformat(t) for t in lookup]
                if any(a >= b for a, b in zip(dates, dates[1:])):
                    raise RuntimeError("Nonmonotonic EOF state vectors")
                states = [[float(v.findtext(tag)) for tag in ("X", "Y", "Z", "VX", "VY", "VZ")] for v in lookup.values()]
                months = dict(zip("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), range(1, 13)))
                differences = []
                matched = 0
                interpolated = []
                for node in md.findall("MDElem[@name='Orbit_State_Vectors']/MDElem"):
                    fields = {a.get("name"): a.text for a in node.findall("MDATTR")}
                    day, mon, rest = fields["time"].split("-", 2)
                    stamp = datetime.fromisoformat(f"{rest[:4]}-{months[mon]:02d}-{int(day):02d}T{rest[5:]}")
                    osv = next((v for t, v in lookup.items() if datetime.fromisoformat(t) == stamp), None)
                    if not dates[0] <= stamp <= dates[-1]:
                        raise RuntimeError("DIMAP time outside EOF; extrapolation refused")
                    start = max(0, min(bisect.bisect_right(dates, stamp) - 4, len(dates) - 8))
                    offsets = [(t - stamp).total_seconds() for t in dates[start:start+8]]
                    weights = []
                    for i, offset in enumerate(offsets):
                        w = 1.0
                        for j, other in enumerate(offsets):
                            if i != j:
                                w *= -other / (offset - other)
                        weights.append(w)
                    predicted = [sum(w * states[start+i][k] for i, w in enumerate(weights)) for k in range(6)]
                    interpolated.append([abs(float(fields[k]) - predicted[i]) for i, k in enumerate(("x_pos", "y_pos", "z_pos", "x_vel", "y_vel", "z_vel"))])
                    if osv is None:
                        continue
                    matched += 1
                    differences.append([abs(float(fields[k]) - float(osv.findtext(tag))) for k, tag in zip(("x_pos", "y_pos", "z_pos", "x_vel", "y_vel", "z_vel"), ("X", "Y", "Z", "VX", "VY", "VZ"))])
                (output / chosen).write_bytes(data)
                (output / chosen.removesuffix(".zip")).write_bytes(xml)
                products.append({"side": side, "official_url": urljoin(index, chosen), "retained_archive_reused": bool(retained), "zip_file_entries": len(files), "duplicate_entries_identical": len(files) == 2, "archive_sha256": hashlib.sha256(data).hexdigest(), "eof_sha256": hashlib.sha256(xml).hexdigest(), "matches_retained_orbit_label": bool(exact), "retained_orbit_label": expected, "vector_count": len(vectors), "matched_vector_times": matched, "maximum_absolute_component_difference": [max(d[i] for d in differences) for i in range(6)] if differences else None, "interpolation": "Eight-node Lagrange diagnostic; no accuracy acceptance threshold", "interpolated_vector_count": len(interpolated), "maximum_interpolated_component_difference_m_mps": [max(d[i] for d in interpolated) for i in range(6)] if interpolated else None, "dimap_sha256": hashlib.sha256(dim.read_bytes()).hexdigest()})
        status = "OFFICIAL_ORBITS_ACQUIRED_NOT_GEOMETRY_VALIDATED"
    except Exception as error:
        status = "FAILED"
        products.append({"error_type": type(error).__name__, "error": str(error)})
    atomic_json(output / "result.json", {"status": status, "offline": args.offline, "products": products, "body_bytes": used, "requests": requests, "maximum_body_bytes": maximum, "scientific_readiness": "NOT_VALIDATED", "radar_downloads": 0})
    print(json.dumps({"status": status, "body_bytes": used, "requests": requests}))
    if status == "FAILED":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
