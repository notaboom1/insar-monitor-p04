"""Fail-closed gate for the retained machine-specific controlled-pair replay.

The historical implementation performed filesystem mutation during import and
embedded an external machine path.  Its retained evidence is not rewritten.
"""
from __future__ import annotations

from pathlib import Path
import sys

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))

from insar_monitor.diagnostic_helpers import DiagnosticBlocked


def main() -> None:
    raise DiagnosticBlocked(
        "BLOCKED: supply the second-epoch assets through a declared project input "
        "and a new output path; machine-specific retained work evidence is not executable"
    )


if __name__ == "__main__":
    main()
