"""Framework-neutral job adapter for the parent InSAR application.

Install/bundle psinsar first. Run execute() in the application's worker
executor. This example does not assume unprovided FastAPI/Celery interfaces.
"""
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Callable
import numpy as np

from psinsar import PipelineConfig, TileConfig, InputError, read_stack, run, run_tiled


@dataclass(frozen=True)
class PSJob:
    run_id: str
    prepared_stack_path: Path
    output_directory: Path
    configuration: dict = field(default_factory=dict)
    resume: bool = False
    tiled: bool = False
    tile_configuration: dict = field(default_factory=dict)
    input_cache_directory: Path | None = None
    stable_controls_npy: Path | None = None


class ClassicPSAdapter:
    engine_name = "psinsar"

    def execute(self, job: PSJob, *, cancelled: Event,
                publish_event: Callable[[dict], None]) -> dict:
        if not isinstance(job.run_id, str) or not job.run_id.strip():
            raise InputError("run_id must be a nonempty string")
        if not isinstance(job.tiled, bool) or not isinstance(job.resume, bool):
            raise InputError("tiled and resume must be boolean")
        configuration = PipelineConfig.from_dict(job.configuration)
        tiles = TileConfig.from_dict(job.tile_configuration) if job.tiled else None
        output = Path(job.output_directory).resolve()
        cache = job.input_cache_directory
        if job.tiled and cache is None:
            cache = output.with_name(output.name + "_input_cache")
        if cache is not None and Path(cache).resolve().is_relative_to(output):
            raise InputError("Input cache must be outside the run directory")
        progress = lambda stage, fraction: publish_event({
            "run_id": job.run_id, "stage": stage, "fraction": fraction})
        stack = read_stack(job.prepared_stack_path, mmap_directory=cache,
                           progress=progress, cancel=cancelled.is_set)
        controls = None if job.stable_controls_npy is None else np.load(job.stable_controls_npy, allow_pickle=False)
        options = dict(output_dir=output, resume=job.resume, cancel=cancelled.is_set,
                       progress=progress, stable_control_mask=controls)
        result = run_tiled(stack, configuration, tiles, **options) if job.tiled else run(stack, configuration, **options)
        return {
            "run_id": job.run_id,
            "processing_status": result.metadata["processing_status"],
            "scientific_status": result.metadata["scientific_status"],
            "quality_status": result.metadata["quality_status"],
            "artifacts": result.artifacts,
            "point_count": len(result.point_ids),
            "units": {"displacement": "mm", "velocity": "mm/year"},
            "observable": "relative_line_of_sight_towards_satellite",
        }
