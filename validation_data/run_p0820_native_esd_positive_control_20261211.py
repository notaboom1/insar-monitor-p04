"""Reproduce the bounded native ESD + unwrap positive-control run."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from isce2_s1._native import backend_info
from isce2_s1.esd_prior import prior_for_pair, validate_esd_prior_scope
from isce2_s1.pipeline import PairConfig, process_pair


DATA = Path(r"E:\project_insar\SWEPOS_2024_10epochs_20261208")
PAIR = DATA / "B2S" / "p0820"
REFERENCE = PAIR / "reference" / "STWK-REFERENCE.SAFE"
SECONDARY = PAIR / "secondary" / "STWK-SECONDARY.SAFE"
DEM = DATA / "auxiliary" / "DEM" / "SWEPOS_AOI_COP-DEM_GLO90_EGM2008_to_WGS84_ellipsoidal_expanded_N63.npz"
REFERENCE_ORBIT = DATA / "auxiliary" / "POEORB" / "S1A_OPER_AUX_POEORB_OPOD_20240828T070608_V20240807T225942_20240809T005942.EOF"
SECONDARY_ORBIT = DATA / "auxiliary" / "POEORB" / "S1A_OPER_AUX_POEORB_OPOD_20240909T070622_V20240819T225942_20240821T005942.EOF"
PRIOR_PATH = ROOT / "validation_data" / "p0820_esd_prior_ambiguity_v2_20261211.json"
OUTPUT = ROOT / "validation_data" / "p0820-native-esd-unwrap-20261211-v2"
REFERENCE_ID = "20240808T051442"
SECONDARY_ID = "20240820T051443"


def main() -> None:
    prior = json.loads(PRIOR_PATH.read_text(encoding="utf-8"))
    validate_esd_prior_scope(prior, [(REFERENCE_ID, SECONDARY_ID)])
    selected_prior = prior_for_pair(prior, REFERENCE_ID, SECONDARY_ID, maximum_shift=0.1)
    config = PairConfig(
        swath="IW2",
        polarization="VV",
        coregistration="esd",
        selected_bursts=(0, 1),
        backend="native",
        tile_rows=16,
        memory_limit_mb=1024,
        half_width=4,
        resampling_kernel="lanczos",
        coherence_estimator="amplitude_weighted",
        looks=(3, 7),
        coherence_window=(5, 5),
        minimum_valid_fraction=0.5,
        minimum_output_fraction=0.01,
        filter_alpha=None,
        unwrap=True,
        unwrap_method="icu_tiled",
        unwrap_minimum_coherence=0.3,
        max_unwrap_pixels=4_000_000,
        unwrap_tile_shape=(1024, 1024),
        unwrap_overlap=64,
        unwrap_minimum_overlap_samples=16,
        esd_maximum_shift=0.1,
        esd_prior=prior,
        esd_minimum_coherence=0.3,
        esd_minimum_samples=32,
        esd_range_step=16,
        esd_azimuth_step=4,
        esd_maximum_samples=1_000_000,
        esd_residual_tolerance_pixels=0.01,
        esd_maximum_iterations=3,
        terrain_visibility=False,
        timeout_seconds=3600,
    )
    config.validate()
    if selected_prior["half_width_pixels"] != 0.022:
        raise RuntimeError("Unexpected pair-specific prior interval")
    if OUTPUT.exists():
        raise FileExistsError(f"Refusing to reuse existing output: {OUTPUT}")

    print("BACKEND " + json.dumps(backend_info(), sort_keys=True), flush=True)
    print("CODE " + str(Path(process_pair.__code__.co_filename).resolve()), flush=True)
    print(
        "LOCKED_RUN "
        + json.dumps(
            {
                "reference": str(REFERENCE),
                "secondary": str(SECONDARY),
                "dem": str(DEM),
                "reference_orbit": str(REFERENCE_ORBIT),
                "secondary_orbit": str(SECONDARY_ORBIT),
                "prior": selected_prior,
                "output": str(OUTPUT),
                "config": config.__dict__,
            },
            sort_keys=True,
            default=list,
        ),
        flush=True,
    )

    def report(event: dict) -> None:
        print("PROGRESS " + json.dumps(event, sort_keys=True, default=list), flush=True)

    manifest = process_pair(
        REFERENCE,
        SECONDARY,
        DEM,
        OUTPUT,
        reference_orbit=REFERENCE_ORBIT,
        secondary_orbit=SECONDARY_ORBIT,
        config=config,
        progress=report,
    )
    print(
        "FINAL "
        + json.dumps(
            {
                "status": manifest.get("status"),
                "scientific_readiness": manifest.get("scientific_readiness"),
                "scientific_acceptance": manifest.get("scientific_acceptance"),
                "output": str(OUTPUT),
                "esd": manifest.get("esd"),
                "bursts": [
                    {
                        "burst": burst.get("burst"),
                        "products": sorted((burst.get("products") or {}).keys()),
                    }
                    for burst in manifest.get("bursts", [])
                ],
            },
            sort_keys=True,
            default=list,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
