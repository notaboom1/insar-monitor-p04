"""Fail-closed admission gate for the historical official-orbit diagnostic."""
from __future__ import annotations

from pathlib import Path
import sys

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))

from insar_monitor.diagnostic_helpers import require_tracked_helper


def main() -> None:
    require_tracked_helper(repo, "scripts/helpers/official_orbit_geometry.py")
    raise RuntimeError("BLOCKED: tracked official-orbit geometry helper has not been supplied")


if __name__ == "__main__":
    main()
