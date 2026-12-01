"""Fail-closed, offline LatestValCover selection for Sentinel-1 processor AUX.

The authoritative AUX delivery metadata (platform, ICID, validity and
creation timestamps) must be supplied by the caller. Selection never infers
mission or validity from a bare data XML, and never performs network access.

Source: SAR-MPC AUX selection FAQ (LatestValCover, July 2024).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from .errors import ProcessingError

_SHA256 = re.compile(r'[0-9a-f]{64}\Z')
_AUX_TYPES = {'AUX_INS', 'AUX_CAL', 'AUX_PP1', 'AUX_PP2'}


def _utc(value, label):
    if not isinstance(value, str) or 'T' not in value:
        raise ProcessingError('AUX_SELECTION_TIME', f'{label} must have an explicit ISO-8601 timezone')
    try:
        timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ProcessingError('AUX_SELECTION_TIME', f'Invalid {label} timestamp') from exc
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ProcessingError('AUX_SELECTION_TIME', f'{label} has no timezone')
    return timestamp.astimezone(timezone.utc)


@dataclass(frozen=True)
class AuxCandidate:
    product_type: str
    platform: str
    icid: int
    validity_start_utc: str
    generated_utc: str
    path: str
    sha256: str
    provenance: str

    def validate(self):
        if self.product_type not in _AUX_TYPES or self.platform not in {'S1A', 'S1B', 'S1C', 'S1D'}:
            raise ProcessingError('AUX_SELECTION_IDENTITY', 'Unknown AUX product type or Sentinel-1 mission')
        if type(self.icid) is not int or self.icid < 0 or self.icid > 255:
            raise ProcessingError('AUX_SELECTION_IDENTITY', 'AUX ICID must be an integer 0..255')
        start = _utc(self.validity_start_utc, 'validity_start_utc')
        generated = _utc(self.generated_utc, 'generated_utc')
        if not _SHA256.fullmatch(self.sha256):
            raise ProcessingError('AUX_SELECTION_IDENTITY', 'AUX requires an actual SHA-256 digest')
        if not isinstance(self.provenance, str) or not self.provenance.strip():
            raise ProcessingError('AUX_SELECTION_IDENTITY', 'AUX metadata source is required')
        p = Path(self.path)
        if p.is_symlink() or not p.is_file():
            raise ProcessingError('AUX_SELECTION_MISSING', 'AUX input is missing or is a symlink')
        digest = hashlib.sha256()
        with p.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024*1024), b''):
                digest.update(chunk)
        if digest.hexdigest() != self.sha256:
            raise ProcessingError('AUX_SELECTION_CHANGED', 'AUX input differs from metadata SHA-256')
        return start, generated


def select_latest_valid(candidates, *, product_type, platform, icid, sensing_start_utc):
    """Pick newest generated AUX with validity_start <= sensing_start.

    This is a strict local implementation of the mission/ICID/LatestValCover
    key. Caller verifies that the metadata originate from a trusted catalogue.
    Two distinct artifacts with equal selection priority are ambiguous.
    """
    if product_type not in _AUX_TYPES or platform not in {'S1A', 'S1B', 'S1C', 'S1D'}:
        raise ProcessingError('AUX_SELECTION_IDENTITY', 'Invalid requested AUX identity')
    if type(icid) is not int or not 0 <= icid <= 255:
        raise ProcessingError('AUX_SELECTION_IDENTITY', 'Invalid requested instrument configuration identifier')
    sensing = _utc(sensing_start_utc, 'sensing_start_utc')
    selected = []
    for c in candidates:
        if not isinstance(c, AuxCandidate):
            raise ProcessingError('AUX_SELECTION_SCHEMA', 'Expected typed AUX candidates')
        # Even excluded candidates must be checked if they have the requested
        # identity: reject an inconsistent or tampered set, not silently skip.
        if (c.platform, c.icid, c.product_type) == (platform, icid, product_type):
            start, generation = c.validate()
            if start <= sensing:
                selected.append((generation, start, c))
    if not selected:
        raise ProcessingError('AUX_SELECTION_NO_MATCH', f'No validated {product_type} for {platform}/ICID={icid} covers {sensing_start_utc}')
    best = max((g, v) for g, v, _ in selected)
    tied = [c for g, v, c in selected if (g, v) == best]
    # Different bytes at identical priority cannot be resolved deterministically.
    if len({c.sha256 for c in tied}) != 1:
        raise ProcessingError('AUX_SELECTION_AMBIGUOUS', 'Multiple distinct AUX releases have identical selection priority')
    return tied[0]


def select_processor_aux(candidates, *, platform, icid, sensing_start_utc, products=('AUX_INS', 'AUX_PP1', 'AUX_CAL')):
    if len(set(products)) != len(products) or any(name not in _AUX_TYPES for name in products):
        raise ProcessingError('AUX_SELECTION_SCHEMA', 'AUX product types must be known and unique')
    return {kind: select_latest_valid(candidates, product_type=kind, platform=platform,
        icid=icid, sensing_start_utc=sensing_start_utc) for kind in products}


def load_aux_manifest(path):
    """Parse a size-limited offline metadata manifest, SHA binding every item."""
    source = Path(path)
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 1024*1024:
        raise ProcessingError('AUX_SELECTION_SCHEMA', 'AUX manifest must be a regular JSON file <=1 MiB')
    def _unique(pairs):
        body = {}
        for key, value in pairs:
            if key in body:
                raise ProcessingError('AUX_SELECTION_SCHEMA', 'Duplicate manifest key')
            body[key] = value
        return body
    try:
        manifest = json.loads(source.read_text(encoding='utf-8'), object_pairs_hook=_unique)
    except (ValueError, UnicodeError) as exc:
        raise ProcessingError('AUX_SELECTION_SCHEMA', 'Invalid AUX manifest JSON') from exc
    if not isinstance(manifest, dict) or manifest.get('schema_version') != '1.0' or set(manifest) != {'schema_version', 'candidates'}:
        raise ProcessingError('AUX_SELECTION_SCHEMA', 'Unsupported AUX manifest schema')
    rows = manifest['candidates']
    if not isinstance(rows, list) or len(rows) > 2000:
        raise ProcessingError('AUX_SELECTION_SCHEMA', 'AUX candidate list must be bounded')
    expected = set(AuxCandidate.__dataclass_fields__)
    candidates = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != expected:
            raise ProcessingError('AUX_SELECTION_SCHEMA', 'AUX candidate has missing or unknown fields')
        path = Path(row['path'])
        if not path.is_absolute():
            row = dict(row)
            row['path'] = str((source.parent / path).resolve())
        candidates.append(AuxCandidate(**row))
    return tuple(candidates)


def resolve_processor_aux_manifest(path, *, platform, icid, sensing_start_utc):
    """Resolve all mandatory S1 RAW AUX inputs for the host worker.

    Each returned path is local, SHA-256 verified, and paired with the
    applicable release provenance. The host must still select the same ICID
    from the actual RAW packet headers, not from a user-entered label.
    """
    selection = select_processor_aux(load_aux_manifest(path), platform=platform,
        icid=icid, sensing_start_utc=sensing_start_utc)
    return {key: {'path': str(Path(item.path).resolve()), 'sha256': item.sha256,
                  'validity_start_utc': item.validity_start_utc,
                  'generated_utc': item.generated_utc, 'provenance': item.provenance,
                  'platform': item.platform, 'icid': item.icid}
            for key, item in selection.items()}
