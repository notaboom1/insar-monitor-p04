"""Build the bundled place-label layers from the pinned source snapshots."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

UA_SHA256 = "0952de2b19b1fed78b041cac415f296c73b663649e1325f0823082c4f7db1024"
WORLD_SHA256 = "9b8e3de09048ef00dfc70357dbb9fa324493f214b5e0ae4daf1aa79a8d10116b"


def checked(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected source digest: {path}")
    return data


def population_zoom(population, capital=False):
    if capital or population >= 5_000_000:
        return 3
    for threshold, zoom in ((1_000_000, 4), (200_000, 5), (50_000, 7), (10_000, 9)):
        if population >= threshold:
            return zoom
    return 11


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ua", type=Path, required=True)
    parser.add_argument("--world", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    ua = checked(args.ua, UA_SHA256).decode("utf-8-sig")
    world = json.loads(checked(args.world, WORLD_SHA256))
    global_rows, ukrainian_cities = [], []
    for feature in world["features"]:
        p = feature["properties"]
        lon, lat = feature["geometry"]["coordinates"][:2]
        population = max(0, int(p.get("POP_MAX") or 0))
        zoom = population_zoom(population, bool(p.get("ADM0CAP")))
        if p.get("ISO_A2") == "UA":
            ukrainian_cities.append((lon, lat, zoom, population, p.get("NAME_UK")))
            continue
        name = p.get("NAME") or p.get("NAME_EN")
        if name and math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -85.05112878 <= lat <= 85.05112878:
            global_rows.append([round(lon, 5), round(lat, 5), p.get("NAME_UK") or name,
                                p.get("NAME_EN") or name, zoom, population])
    ua_rows = []
    for row in csv.DictReader(ua.splitlines()):
        if not (row["level"] == "4" or row["category"] == "K") or not row["lat"] or not row["lon"]:
            continue
        lon, lat = float(row["lon"]), float(row["lat"])
        if not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -85 <= lat <= 85):
            continue
        name, category = row["name"], row["category"]
        zoom, priority = {"K": (3, 5000000), "M": (8, 1000), "X": (9, 100), "C": (11, 10)}.get(category, (11, 1))
        if category in ("M", "K"):
            matches = [((x-lon)**2 + (y-lat)**2, x, y, pop, z) for x, y, z, pop, uk in ukrainian_cities
                       if uk == name and abs(x-lon) < .5 and abs(y-lat) < .5]
            if matches:
                _, lon, lat, priority, zoom = min(matches)
        ua_rows.append([round(lon, 5), round(lat, 5), name, name, zoom, priority])
    args.output.mkdir(parents=True, exist_ok=True)
    for filename, rows in (("places-ua.json", ua_rows), ("places-world.json", global_rows)):
        rows.sort(key=lambda row: (-row[5], row[2], row[0], row[1]))
        (args.output / filename).write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")),
                                           encoding="utf-8")
        print(filename, len(rows))


if __name__ == "__main__":
    main()
