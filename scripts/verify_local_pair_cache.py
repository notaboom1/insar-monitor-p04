"""Bounded offline cache verification on copies of the retained real pair."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor import multiburst_runner as runner
from insar_monitor.download_config import DownloadSettings
from insar_monitor.provenance import atomic_json


def main():
    destination = repo / "work/local-real-pair-cache-v2-20261010"
    if os.name == "nt":
        destination = Path("\\\\?\\" + str(destination.resolve()))
    if destination.exists():
        raise RuntimeError("Choose a fresh evidence path; existing output is preserved")
    settings = DownloadSettings(max_unpacked_bytes=1024**3, reserve_free_bytes=512*1024**2,
                                max_transfer_bytes=1024**3, deadline_s=900)
    deadline = time.monotonic() + settings.deadline_s
    origins = {"reference": Path(r"C:\Nick\insar\ref"), "secondary": Path(r"C:\Nick\insar\sec")}
    sources = {}
    inventories = {}
    total = 0
    for side, origin in origins.items():
        candidates = list(origin.glob("*.SAFE"))
        if len(candidates) != 1:
            raise RuntimeError("Expected exactly one retained SAFE per epoch")
        sources[side] = candidates[0]
        inventories[side] = runner._safe_inventory(candidates[0], deadline)
        total += runner._tree_bytes(candidates[0])
    if total > settings.max_unpacked_bytes or shutil.disk_usage(repo).free < total + settings.reserve_free_bytes:
        raise RuntimeError("Local copy would exceed size/disk limits")
    destination.mkdir()
    copied = 0
    for side, source in sources.items():
        target = destination / side / source.name
        for relative in inventories[side]:
            src, dst = source / relative, target / relative
            if src.is_symlink() or src.is_junction():
                raise RuntimeError("Source changed to a linked file")
            dst.parent.mkdir(parents=True, exist_ok=True)
            with src.open("rb") as inp, dst.open("xb") as out:
                while chunk := inp.read(1024*1024):
                    copied += len(chunk)
                    if copied > settings.max_unpacked_bytes or time.monotonic() >= deadline:
                        raise RuntimeError("Local copy exceeded size/deadline")
                    if shutil.disk_usage(destination).free < len(chunk) + settings.reserve_free_bytes:
                        raise RuntimeError("Local copy would breach disk reserve")
                    out.write(chunk)
        if runner._safe_inventory(target, deadline) != inventories[side]:
            raise RuntimeError("Copied SAFE differs from source")
    plan = json.loads((repo / "work/kyiv-pilot-2km-january-2021-2burst-subset.json").read_text(encoding="utf-8"))
    registration = runner.checkpoint_local_multiburst_pair(plan, 0, 0, 1, destination, settings=settings)
    def prohibit(*args, **kwargs):
        raise AssertionError("Offline verification must not invoke upstream")
    runner._run_burst2safe = prohibit
    runner.shutil.which = prohibit
    report = runner.assemble_multiburst_pair(plan, 0, 0, 1, destination,
        repo / "work/p11-real-cache-reuse-20261010.json", resume=True, offline=True, settings=settings)
    if not all(command["cache_hit"] for command in report["commands"]):
        raise AssertionError("Both epochs must be cache hits")
    for side, source in sources.items():
        if runner._safe_inventory(source, deadline) != inventories[side]:
            raise RuntimeError("Source integrity changed during verification")
    atomic_json(repo / "work/p11-real-cache-verification-20261010.json", {
        "status": "PASSED", "scope": "REAL_LOCAL_SAFE_CACHE_REUSE_NOT_SCIENTIFIC_VALIDATION",
        "source_paths": {side: str(path) for side, path in sources.items()},
        "source_sha256": inventories, "source_unchanged": True, "copied_bytes": copied,
        "registration": registration, "cache_hits": 2, "authenticated_downloads": 0,
        "upstream_invoked": False, "scientific_readiness": "NOT_VALIDATED"})
    print(json.dumps({"status": "PASSED", "copied_bytes": copied, "cache_hits": 2}))


if __name__ == "__main__":
    main()
