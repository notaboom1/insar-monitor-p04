"""Embeddable PS-InSAR engine; scientific acceptance is dataset-specific."""
__version__ = "0.2.0"

from .model import Stack, InputError, ProcessingCancelled, stack_from_complex, topo_sensitivity

__all__ = ["Stack", "InputError", "ProcessingCancelled", "stack_from_complex", "topo_sensitivity",
           "PipelineConfig", "run", "TileConfig", "run_tiled", "read_stack", "write_stack", "read_result"]


def __getattr__(name):
    if name in ("TileConfig", "run_tiled"):
        from .tiling import TileConfig, run_tiled
        return {"TileConfig": TileConfig, "run_tiled": run_tiled}[name]
    if name in ("PipelineConfig", "run"):
        from .pipeline import PipelineConfig, run
        return {"PipelineConfig": PipelineConfig, "run": run}[name]
    if name in ("read_stack", "write_stack", "read_result"):
        from .io import read_stack, write_stack, read_result
        return {"read_stack": read_stack, "write_stack": write_stack, "read_result": read_result}[name]
    raise AttributeError(name)
