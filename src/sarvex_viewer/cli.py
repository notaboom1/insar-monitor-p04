"""Run the viewer on loopback only."""

import argparse
from pathlib import Path

import uvicorn

from .catalog import Catalog
from .models import Limits
from .server import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "root", type=Path, help="Job output directory containing the viewer catalog"
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--workers", type=int, default=2, help="Concurrent heavy data requests")
    parser.add_argument("--max-preview", type=int, default=1200)
    parser.add_argument("--cache-mib", type=int, default=48)
    args = parser.parse_args()
    limits = Limits(
        workers=args.workers, max_preview=args.max_preview, cache_bytes=args.cache_mib * 1024**2
    )
    uvicorn.run(
        create_app(Catalog(args.root, limits)),
        host="127.0.0.1",
        port=args.port,
        proxy_headers=False,
        access_log=False,
    )


if __name__ == "__main__":
    main()
