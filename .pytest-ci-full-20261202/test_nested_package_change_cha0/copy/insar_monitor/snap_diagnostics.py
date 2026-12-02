"""Offline import of SNAP ESD estimates; never a scientific acceptance gate."""
from __future__ import annotations

import math
from pathlib import Path

from .safe_validation import _xml
from .transfer import IntegrityError, file_sha256


def snap_run_diagnostic_status(process_status: dict) -> str:
    """A zero exit alone cannot bind retained outputs to a successful run."""
    if not isinstance(process_status, dict):
        raise IntegrityError('Invalid SNAP process status')
    code = process_status.get('exit_code')
    if code is not None and (type(code) is not int):
        raise IntegrityError('SNAP exit code must be an integer or null')
    for key in ('timed_out', 'outputs_fresh', 'source_dimap_unchanged'):
        if key in process_status and type(process_status[key]) is not bool:
            raise IntegrityError(f'SNAP {key} must be boolean')
    complete = (code == 0 and process_status.get('timed_out') is False
                and process_status.get('outputs_fresh') is True
                and process_status.get('source_dimap_unchanged') is True)
    return ('POST_CORRECTION_ESD_ESTIMATED_NOT_INDEPENDENTLY_VALIDATED' if complete
            else 'PARTIAL_POST_CORRECTION_ESD_OUTPUT_RUN_NOT_SUCCESSFUL')


def _named(parent, name):
    matches = parent.findall(f"MDElem[@name='{name}']")
    if len(matches) != 1:
        raise IntegrityError(f'Missing or ambiguous SNAP metadata: {name}')
    return matches[0]


def _fields(node, required):
    fields = {}
    for attr in node.findall('MDATTR'):
        name = attr.get('name')
        if name not in required | {'weight', 'searchBoundary', 'count'}:
            continue
        if name in fields:
            raise IntegrityError('Duplicate ESD field')
        try:
            raw = (attr.text or '').strip()
            value = int(raw) if name.endswith('Index') or name == 'count' else float(raw)
        except ValueError:
            raise IntegrityError('Invalid numeric ESD field') from None
        if not math.isfinite(value) or (name.endswith('Index') or name == 'count') and value < 0:
            raise IntegrityError('Nonfinite or negative ESD index/count')
        if name.endswith('Shift') and attr.get('unit') != 'pixel':
            raise IntegrityError('ESD shift must explicitly use pixel units')
        fields[name] = value
    if not required <= fields.keys():
        raise IntegrityError('Incomplete ESD record')
    return fields


def inspect_snap_esd(path: Path) -> dict:
    """Read bounded DIMAP metadata without opening bands or following references."""
    path = Path(path)
    root = _xml(path, 16 * 1024 * 1024)
    if root.tag != 'Dimap_Document':
        raise IntegrityError('Expected a SNAP DIMAP document')
    sources = root.find('Dataset_Sources')
    if sources is None:
        raise IntegrityError('Missing SNAP Dataset_Sources')
    esd = _named(_named(_named(sources, 'metadata'), 'Abstracted_Metadata'), 'ESD Measurement')
    specifications = {
        'Overall_Range_Azimuth_Shift': {'rangeShift', 'azimuthShift'},
        'Range_Shift_Per_Burst': {'rangeShift', 'burstIndex'},
        'Azimuth_Shift_Per_Burst': {'azimuthShift', 'burstIndex'},
        'Azimuth_Shift_Per_Overlap': {'azimuthShift', 'overlapIndex'},
        'Azimuth_Shift_Per_Block': {'azimuthShift', 'overlapIndex', 'blockIndex'},
    }
    pairs = []
    seen_pairs = set()
    for pair in esd.findall('MDElem'):
        identity = pair.get('name')
        if identity == 'Network':
            continue  # SNAP's separate graph-integration metadata is not a pair record.
        if not identity or identity in seen_pairs:
            raise IntegrityError('Missing or duplicate ESD pair identity')
        seen_pairs.add(identity)
        sections = {}
        swath_sets = []
        for section, required in specifications.items():
            swaths = {}
            for swath in _named(pair, section).findall('MDElem'):
                name = swath.get('name')
                if name not in {'IW1', 'IW2', 'IW3'} or name in swaths:
                    raise IntegrityError('Invalid or duplicate ESD swath')
                if section == 'Overall_Range_Azimuth_Shift':
                    swaths[name] = _fields(swath, required)
                else:
                    count = _fields(swath, {'count'})['count']
                    records = [_fields(record, required) for record in swath.findall('MDElem')]
                    keys = [tuple(record[key] for key in sorted(required) if key.endswith('Index')) for record in records]
                    if count != len(records) or count == 0 or len(set(keys)) != len(keys):
                        raise IntegrityError('ESD record count mismatch, empty section or duplicate indices')
                    swaths[name] = records
            if not swaths:
                raise IntegrityError('Missing ESD swath records')
            sections[section] = swaths
            swath_sets.append(set(swaths))
        if any(swaths != swath_sets[0] for swaths in swath_sets):
            raise IntegrityError('ESD sections disagree on swaths')
        pairs.append({'identity': identity, 'sections': sections})
    if not pairs:
        raise IntegrityError('No ESD estimates present')
    return {
        'status': 'SNAP_ESD_ESTIMATES_IMPORTED_NOT_INSAR_READY',
        'scientific_validation': 'NOT_VALIDATED',
        'source': {'path': str(path.resolve()), 'sha256': file_sha256(path)},
        'shift_unit': 'pixel', 'pairs': pairs,
        'limitations': [
            'Processor estimates are not independent post-correction residual measurements.',
            'Raw signed values are preserved; overall and overlap/block signs can differ.',
            'No physical displacement, millimetre accuracy or acceptance threshold is inferred.',
            'Raster bands and external references were not read; provenance comes from supplied metadata.',
        ],
    }
