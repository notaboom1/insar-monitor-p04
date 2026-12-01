"""Convert a bounded prepared ISCE crop; no MintPy, ISCE installation or SLC run."""
from insar_monitor.processing.native_sbas_isce import main


if __name__ == "__main__":
    raise SystemExit(main())
