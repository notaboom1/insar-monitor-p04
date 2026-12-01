"""PyInstaller entry point for the standalone native SBAS component."""
from insar_monitor.processing.native_sbas_cli import main

if __name__ == "__main__":
    raise SystemExit(main())
