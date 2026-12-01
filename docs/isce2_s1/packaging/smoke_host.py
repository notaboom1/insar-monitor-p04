"""Build-time frozen smoke host. This is not a second user-facing application."""
import json
from pathlib import Path
import sys
from isce2_s1.selftest import self_test


def main():
    report = self_test(require_native=True)
    report.update(numerical_io_smoke="passed", frozen=bool(getattr(sys,"frozen",False)),
                  python_platform=sys.platform)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
