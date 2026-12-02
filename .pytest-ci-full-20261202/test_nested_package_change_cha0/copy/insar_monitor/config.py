"""Validated deployment settings. Precedence: defaults < TOML < INSAR_* environment.
No credentials, service URLs or executable paths are accepted through web requests.
"""
from __future__ import annotations
import os
import tomllib
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    connect_timeout_s: float = Field(default=10, gt=0, le=60)
    read_timeout_s: float = Field(default=45, gt=0, le=300)
    search_deadline_s: float = Field(default=180, gt=0, le=1800)
    retries: int = Field(default=2, ge=0, le=5)
    retry_backoff_s: float = Field(default=0.5, ge=0, le=10)
    max_response_bytes: int = Field(default=32_000_000, ge=1024, le=200_000_000)
    max_requests: int = Field(default=128, ge=1, le=1000)
    page_size: int = Field(default=500, ge=2, le=10000)
    data_dir: Path = Path("work/runs")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

class StackPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    # These are metadata-screening defaults, not a PS/SBAS suitability certificate.
    min_acquisitions: int = Field(default=3, ge=2, le=10000)
    min_coverage_fraction: float = Field(default=0.999, gt=0, le=1)
    max_gap_days: float = Field(default=36, gt=0, le=3660)
    max_edge_gap_days: float = Field(default=36, gt=0, le=3660)
    min_temporal_fraction: float = Field(default=0.5, ge=0, le=1)


def load_settings(path: Path | None = None) -> Settings:
    explicit = path or (Path(os.environ["INSAR_CONFIG"]) if "INSAR_CONFIG" in os.environ else None)
    values = {}
    if explicit:
        with explicit.open("rb") as stream:
            doc = tomllib.load(stream)
        if set(doc) - {"catalogue", "download"}:
            raise ValueError("Unknown TOML section; supported: catalogue, download")
        values.update(doc.get("catalogue", {}))
    for field in Settings.model_fields:
        env = f"INSAR_{field.upper()}"
        if env in os.environ:
            values[field] = os.environ[env]
    return Settings.model_validate(values)
