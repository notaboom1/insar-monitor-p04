"""Create a metadata-only fixture with the pinned MintPy 1.6.2 HDF5 writer.

This deliberately writes an empty date dataset: it contains no acquisition,
displacement or campaign values and is not a usable MintPy SBAS reference.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform

import h5py
import numpy as np
from mintpy.utils import writefile


VERSION = "1.6.2"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "mintpy-1.6.2-writer-fixture"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    output_dir = parser.parse_args().output_dir.resolve()
    installed = importlib.metadata.version("mintpy")
    if installed != VERSION:
        raise SystemExit(f"Expected mintpy=={VERSION}; found {installed}")
    if output_dir.exists() and any(output_dir.iterdir()):
        raise SystemExit(f"Refusing to overwrite non-empty fixture directory: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    product = output_dir / "timeseries-metadata.h5"
    metadata = {
        "FILE_TYPE": "timeseries",
        "LENGTH": 2,
        "WIDTH": 2,
        "REF_X": 1,
        "REF_Y": 0,
    }
    # MintPy's writer requires a date dataset for FILE_TYPE=timeseries. An
    # empty array exercises serialization without fabricating acquisition data.
    writefile.write(
        {"date": np.asarray([], dtype="S8")},
        str(product),
        metadata=metadata,
        print_msg=False,
    )

    serialized = {}
    with h5py.File(product, "r") as h5:
        if set(h5.keys()) != {"date"} or h5["date"].shape != (0,):
            raise RuntimeError("Fixture unexpectedly contains non-metadata product data")
        for key in ("REF_X", "REF_Y"):
            value = h5.attrs[key]
            if not isinstance(value, str) or value != str(metadata[key]):
                raise RuntimeError(f"MintPy did not serialize {key} as its expected decimal string")
            serialized[key] = {
                "value": value,
                "python_type": type(value).__name__,
                "hdf5_dtype": str(h5.attrs.get_id(key).dtype),
            }

    report = {
        "schema_version": "mintpy-writer-fixture-evidence/1",
        "fixture_scope": "metadata_serialization_only",
        "scientific_reference": False,
        "campaign_data": False,
        "sentinel_data": False,
        "mintpy_version": installed,
        "writer": "mintpy.utils.writefile.write",
        "python_version": platform.python_version(),
        "input_metadata": {
            key: {"value": value, "python_type": type(value).__name__}
            for key, value in metadata.items()
        },
        "serialized_reference_attributes": serialized,
        "dataset_inventory": {"date": {"shape": [0], "dtype": "|S8"}},
        "output": {
            "path": product.name,
            "bytes": product.stat().st_size,
            "sha256": sha256(product),
        },
        "limitation": (
            "This empty metadata fixture is not a complete MintPy SBAS export and cannot "
            "serve as a numerical comparison reference."
        ),
    }
    (output_dir / "fixture.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
