"""Local acquisition limits, separate from catalogue and web input."""
from __future__ import annotations
import os
import tomllib
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field


class DownloadSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, allow_inf_nan=False)
    cache_dir: Path = Path('work/burst-cache')
    connect_timeout_s: float = Field(default=10, gt=0, le=120)
    read_timeout_s: float = Field(default=60, gt=0, le=300)
    deadline_s: float = Field(default=900, gt=0, le=7200)
    retries: int = Field(default=3, ge=0, le=10)
    max_requests: int = Field(default=64, ge=1, le=500)
    poll_interval_s: float = Field(default=2, gt=0, le=60)
    max_archive_bytes: int = Field(default=512 * 1024**2, ge=1024, le=4 * 1024**3)
    max_transfer_bytes: int = Field(default=768 * 1024**2, ge=1024, le=8 * 1024**3)
    max_unpacked_bytes: int = Field(default=768 * 1024**2, ge=1024, le=8 * 1024**3)
    reserve_free_bytes: int = Field(default=512 * 1024**2, ge=0)
    max_zip_members: int = Field(default=512, ge=1, le=10000)
    max_xml_bytes: int = Field(default=32 * 1024**2, ge=1024, le=256 * 1024**2)
    checkpoint_bytes: int = Field(default=8 * 1024**2, ge=1024, le=64 * 1024**2)


def load_download_settings(path: Path | None = None) -> DownloadSettings:
    explicit = path or (Path(os.environ['INSAR_CONFIG']) if 'INSAR_CONFIG' in os.environ else None)
    values = {}
    if explicit:
        with explicit.open('rb') as f:
            doc = tomllib.load(f)
        if set(doc) - {'catalogue', 'download'}:
            raise ValueError('Unknown TOML section; supported: catalogue, download')
        values.update(doc.get('download', {}))
    for field in DownloadSettings.model_fields:
        key = 'INSAR_DOWNLOAD_' + field.upper()
        if key in os.environ:
            values[field] = os.environ[key]
    return DownloadSettings.model_validate(values)
