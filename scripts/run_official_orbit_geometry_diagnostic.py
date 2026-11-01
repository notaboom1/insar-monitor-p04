"""Replay retained range-Doppler diagnostic using original public EOF vectors.

Creates a separate reproducible script/report; no input rasters are modified.
"""
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
base = repo / "work/snap-windows-pair-20261009"
source = base / "audit_cross_epoch_range_doppler_20261010.py"
target = base / "audit_cross_epoch_official_eof_20261010.py"
orbit_root = repo / "work/precise-orbit-provenance-0df401101f3e4dc7beecc574b93805ae"
orbits = {side: next(orbit_root.glob(platform + "*.EOF")) for side, platform in (("reference", "S1B"), ("secondary", "S1A"))}
text = source.read_text(encoding="utf-8")
start = text.index("def load_orbit(")
end = text.index("\n\ndef load_dem()", start)
replacement = '''def load_orbit(path):
    side = "reference" if path.name.startswith("reference") else "secondary"
    paths = ORBIT_PATHS
    eof = _xml(Path(paths[side]), 8 * 1024 * 1024)
    nodes = eof.findall("Data_Block/List_of_OSVs/OSV")
    dates = [utc(n.findtext("UTC").removeprefix("UTC=")) for n in nodes]
    state = np.asarray([[float(n.findtext(k)) for k in ("X", "Y", "Z", "VX", "VY", "VZ")] for n in nodes])
    for node in nodes:
        for tag in ("X", "Y", "Z"):
            if node.find(tag).get("unit") != "m":
                raise ValueError("Unexpected EOF position unit")
        for tag in ("VX", "VY", "VZ"):
            if node.find(tag).get("unit") != "m/s":
                raise ValueError("Unexpected EOF velocity unit")
    times = np.asarray([(t-dates[0]).total_seconds() for t in dates])
    if len(dates) < 8 or not np.all(np.diff(times) > 0) or not np.all(np.isfinite(state)):
        raise ValueError("Invalid precise EOF vectors")
    return times, state, Path(paths[side]).name, dates[0]
'''
replacement = "ORBIT_PATHS = " + repr({k: str(v) for k, v in orbits.items()}) + "\n\n" + replacement
text = text[:start] + replacement + text[end:]
text = text.replace('base / "reference-orbit.dim",', 'Path(ORBIT_PATHS["reference"]),')
text = text.replace('base / "secondary-orbit.dim",', 'Path(ORBIT_PATHS["secondary"]),')
text = text.replace('cross-epoch-range-doppler-20261010.json', 'cross-epoch-official-eof-20261010.json')
text = text.replace("that date's labelled SNAP precise-orbit DIMAP", "that date's original official ESA precise EOF vectors")
text = text.replace('SNAP DIMAP vectors interpreted as ECEF metres and metres/second. Labels identify AUX_POEORB intervals, but original EOF archives are not present for independent authenticity verification.', 'Original public ESA AUX_POEORB vectors; position and velocity XML units verified. Same orbit filenames as retained DIMAP labels; hashes recorded separately. Orbit accuracy is not independently accepted.')
text = text.replace('SNAP DIMAP precise-orbit labels/time intervals were audited; original EOF archives and frame/unit provenance are not independently authenticated.', 'Official EOF archive source and hashes are recorded in the provenance report; external ground truth and orbit accuracy acceptance remain unavailable.')
target.write_text(text, encoding="utf-8")
print(target)
