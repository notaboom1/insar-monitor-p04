"""Strict readers for the internal-calibration subset of original Sentinel AUX XML.

Names and units follow S1-RS-MDA-52-7443, issue 3/14, tables 6-14--6-25,
and the published AUX_INS/AUX_PP1 XSD. No auxiliary values are fabricated.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import math
import xml.etree.ElementTree as ET

import numpy as np

from .errors import ProcessingError
from .runtime import sha256_file


# Code 11 is platform-dependent: TA on S1A/B, transmit isolation on S1C/D.
SIGNALS_S1AB = {'Echo': 0, 'Noise': 1, 'TxCal': 8, 'RxCal': 9, 'EpdnCal': 10,
                'TaCal': 11, 'ApdnCal': 12, 'TxHCalIso': 15}
SIGNALS_S1CD = {'Echo': 0, 'Noise': 1, 'TxCal': 8, 'RxCal': 9, 'EpdnCal': 10,
                'TxCalIso': 11}
SIGNALS = SIGNALS_S1AB  # public backwards-compatible alias


def signals_for_platform(platform):
    if platform in {'S1A', 'S1B'}:
        return SIGNALS_S1AB
    if platform in {'S1C', 'S1D'}:
        return SIGNALS_S1CD
    raise ProcessingError('RAW_CAL_PLATFORM', 'Unknown Sentinel-1 platform')

METHODS = {'PCC2', 'Average', 'Isolation Subtraction', 'PCC2 And Isolation Subtraction'}


def _error(message):
    raise ProcessingError('RAW_CAL_AUXILIARY', message)


def _one(element, name):
    found = element.findall(name)
    if len(found) != 1:
        _error(f'Expected exactly one {name} in {element.tag}')
    return found[0]


def _text(element, name):
    value = (_one(element, name).text or '').strip()
    if not value:
        _error(f'Empty auxiliary field {name}')
    return value


def _number(element, name):
    try:
        value = float(_text(element, name))
    except (TypeError, ValueError):
        _error(f'Invalid number in {name}')
    if not math.isfinite(value):
        _error(f'Nonfinite auxiliary number {name}')
    return value


def _integer(element, name):
    raw = _text(element, name)
    try:
        result = int(raw)
    except ValueError:
        _error(f'Invalid integer in {name}')
    if result < 0 or str(result) != raw:
        _error(f'Expected nonnegative canonical integer in {name}')
    return result


def _boolean(element, name):
    value = _text(element, name)
    if value not in {'true', 'false', '0', '1'}:
        _error(f'Invalid boolean {name}')
    return value in {'true', '1'}


def _complex(element, name):
    item = _one(element, name)
    result = complex(_number(item, 're'), _number(item, 'im'))
    if abs(result) == 0:
        _error(f'{name} cannot be zero')
    return result


def _array(element, name, *, complex_values=False, integer=False):
    item = _one(element, name)
    try:
        count = int(item.attrib['count'])
        tokens = (item.text or '').split()
        if not 0 < count <= 100_000 or len(tokens) != count*(2 if complex_values else 1):
            raise ValueError('count')
        values = np.array([int(v) if integer else float(v) for v in tokens],
                          dtype=np.int64 if integer else np.float64)
    except (KeyError, ValueError, OverflowError):
        _error(f'Invalid count or values for {name}')
    if not np.all(np.isfinite(values)):
        _error(f'Nonfinite {name}')
    if complex_values:
        values = values[::2] + 1j*values[1::2]
    values.flags.writeable = False
    return values


def _records(element, name, child):
    listing = _one(element, name)
    records = listing.findall(child)
    try:
        count = int(listing.attrib['count'])
    except (KeyError, ValueError):
        _error(f'Missing or invalid count in {name}')
    if not 0 < count <= 100_000 or len(records) != count or len(listing) != count:
        _error(f'List count mismatch in {name}')
    return records


def _load(path, kind, platform, *, maximum_bytes=16*1024*1024):
    original = Path(path)
    if original.is_symlink():
        _error('Auxiliary paths cannot be symbolic links')
    if original.is_dir():
        choices = sorted((original/'data').glob('*-aux-'+kind+'.xml'))
        if len(choices) != 1:
            _error(f'AUX_{kind.upper()} SAFE must contain one matching XML')
        original = choices[0]
    if not original.is_file() or original.is_symlink() or original.stat().st_size > maximum_bytes:
        _error(f'Missing, symbolic, or oversized AUX_{kind.upper()} XML')
    # Original mission-specific filenames carry the mission even when the
    # caller has staged just the data XML. A renamed XML remains explicitly
    # unbound to a validity manifest in the returned provenance.
    filename = original.name.lower()
    if filename.startswith(('s1a-', 's1b-', 's1c-', 's1d-')) and not filename.startswith(platform.lower()+'-'):
        _error('Auxiliary mission does not match the RAW platform')
    raw = original.read_bytes()
    if b'<!doctype' in raw.lower() or b'<!entity' in raw.lower():
        _error('DTD and entity declarations are forbidden in auxiliary XML')
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        _error(f'Invalid auxiliary XML: {exc}')
    # Sentinel auxiliary XML normally has no namespace; namespace stripping is
    # limited to element tags and duplicate children still fail _one/_records.
    for item in root.iter():
        item.tag = item.tag.rsplit('}', 1)[-1]
    expected = 'auxiliaryInstrument' if kind == 'ins' else 'l1AuxiliaryProcessorParameters'
    if root.tag != expected:
        _error(f'Expected {expected}, found {root.tag}')
    return root, original.resolve()


@dataclass(frozen=True)
class PCCRule:
    signal: str
    order: tuple[int, ...]
    method: str


def _rules(element, name, platform):
    signals = signals_for_platform(platform)
    output = {}
    for record in _records(element, name, 'pccParams'):
        signal, method = _text(record, 'signal'), _text(record, 'method')
        if platform in {'S1C','S1D'} and signal == 'TxCallso':
            signal = 'TxCalIso'  # original instrument documentation spelling
        order = tuple(int(x) for x in _array(record, 'order', integer=True))
        if (signal not in signals or signals[signal] < 8 or signal in output
                or method not in METHODS or not order or min(order) < 1
                or len(set(order)) != len(order) or max(order) > 100_000):
            _error(f'Invalid or duplicate PCC rule {signal}')
        if method in {'PCC2', 'PCC2 And Isolation Subtraction'} and len(order) % 2:
            _error('PCC2 requires an even number of selected pulses')
        if method == 'Isolation Subtraction' and len(order) != 1:
            _error('Isolation subtraction requires one nominal/isolation pulse')
        output[signal] = PCCRule(signal, order, method)
    required = ({'TxCal', 'RxCal', 'EpdnCal', 'TaCal', 'ApdnCal'}
                if platform in {'S1A','S1B'} else {'TxCal', 'RxCal', 'EpdnCal'})
    if not required.issubset(output):
        _error(f'{platform} calibration is missing required RF-path rules')
    if 'Isolation' in output['TxCal'].method:
        isolator = 'TxHCalIso' if platform in {'S1A','S1B'} else 'TxCalIso'
        if isolator not in output:
            _error('Transmit isolation rule has no matching isolation signal')
    if not set(output) <= set(signals):
        _error('Calibration rules contain signal types of a different platform')
    return output


@dataclass(frozen=True)
class ChannelCalibration:
    swath: str
    polarization: str
    pg_reference: complex
    model_interval: float
    model_values: np.ndarray
    extracted_gain: complex
    nominal_gain: complex
    time_delay: float
    swst_bias: float
    azimuth_time_bias: float
    replica_rules: dict
    pg_rules: dict
    amplitude_coefficients: np.ndarray
    phase_coefficients: np.ndarray
    nominal_pulse_length: float


@dataclass(frozen=True)
class CalibrationAuxiliary:
    platform: str
    product_id: str
    channels: dict
    timelines: dict
    delta_guard: float
    delta_suppr: float
    delta_tx_latch: float
    replica_source: str
    pg_source: str
    thresholds: dict
    input_paths: tuple[Path, ...]
    inputs: tuple[dict, ...]


def load_calibration_auxiliary(aux_ins, aux_pp1, *, platform, product_id, cancelled=None):
    """Read original schema fields, including their declared units and sources.

The original XML contains no validity end date. The caller must select the
applicable auxiliary release; byte provenance is preserved, never advertised as
an independently verified mission-release validity decision.
"""
    signals_for_platform(platform)
    instrument, ins_path = _load(aux_ins, 'ins', platform)
    processor, pp1_path = _load(aux_pp1, 'pp1', platform)
    products = [p for p in _records(processor, 'productList', 'product') if _text(p, 'productId') == product_id]
    if len(products) != 1:
        _error('AUX_PP1 product_id must select exactly one product record')
    pre = _one(products[0], 'preProcParams')
    if not _boolean(pre, 'performInternalCalibrationFlag'):
        raise ProcessingError('RAW_CAL_DISABLED', 'AUX_PP1 explicitly disables internal calibration')
    replica_source, pg_source = _text(pre, 'chirpReplicaSource'), _text(pre, 'pgSource')
    if replica_source not in {'Nominal', 'Extracted'} or pg_source not in {'Model', 'Extracted'}:
        _error('Unsupported replica/PG source in AUX_PP1')
    t = _one(pre, 'replicaThresholds')
    names = ('maxXCorrPulseIrw', 'maxXCorrPulsePslr', 'maxXCorrPulseIslr',
             'maxPgAmpStdFraction', 'maxPgPhaseStdFraction', 'maxPgAmpError',
             'maxPgPhaseError', 'maxNumInvalidPgValFraction')
    thresholds = {name: _number(t, name) for name in names}
    if any(thresholds[k] < 0 for k in names if k not in {'maxXCorrPulsePslr','maxXCorrPulseIslr'}):
        _error('Negative calibration threshold')
    if thresholds['maxNumInvalidPgValFraction'] > 1:
        _error('Invalid-PG fraction must be in [0,1]')
    pulse = {}
    for swath in _records(instrument, 'swathParamsList', 'swathParams'):
        sw = _text(swath, 'swath')
        for p in _records(swath, 'pulseParamsList', 'pulseParams'):
            key = (sw, _text(p, 'polarisation'))
            if key in pulse:
                _error('Duplicate nominal pulse parameters')
            pulse[key] = (_array(p, 'amplitudeCoefficients'), _array(p, 'phaseCoefficients'),
                          _number(p, 'nominalTxPulseLength'))
    channels = {}
    for record in _records(instrument, 'internalCalibrationParamsList', 'internalCalibrationParams'):
        key = (_text(record, 'swath'), _text(record, 'polarisation'))
        if key in channels or key not in pulse or key[1] not in {'HH','HV','VV','VH'}:
            _error('Duplicate or incomplete channel calibration parameters')
        model = _one(record, 'pgProductModel')
        interval, values = _number(model, 'pgModelInterval'), _array(model, 'values', complex_values=True)
        if interval <= 0 or len(values) < 2 or np.any(abs(values) == 0):
            _error('PG model needs nonzero values and a positive interval')
        channels[key] = ChannelCalibration(*key, _complex(record, 'pgReference'), interval, values,
            _complex(record, 'extractedGain'), _complex(record, 'nominalGain'),
            _number(record, 'timeDelay'), _number(record, 'swstBias'), _number(record, 'azimuthTimeBias'),
            _rules(record, 'replicaPccParamsList', platform), _rules(record, 'pgPccParamsList', platform), *pulse[key])
    timelines = {}
    for timeline in _records(instrument, 'timelineList', 'timeline'):
        ecc = _integer(timeline, 'eccNumber')
        if ecc in timelines:
            _error('Duplicate ECC timeline')
        maps = {}
        for m in _records(timeline, 'swathMapList', 'swathMap'):
            code, swath = _integer(m, 'swathNumber'), _text(m, 'swath')
            if code in maps:
                _error('Duplicate instrument swath mapping')
            maps[code] = swath
        patterns, first_swath = set(), None
        for sequence in _records(timeline, 'sequenceList', 'sequence'):
            repeat = _boolean(sequence, 'repeat')
            for isp in _records(sequence, 'ispList', 'isp'):
                swath, signal = _text(isp, 'swath'), _text(isp, 'signal')
                band, count = _text(isp, 'bandwidth'), _integer(isp, 'numPri')
                if band not in {'Image', 'Full'} or count <= 0:
                    _error('Invalid bandwidth or PRI count in AUX_INS timeline')
                if signal in signals_for_platform(platform) and signals_for_platform(platform)[signal] >= 8:
                    patterns.add((swath, signal, band, count))
                if repeat and signal == 'Echo' and first_swath is None:
                    first_swath = swath
        timelines[ecc] = {'mode': _text(timeline, 'mode'), 'swath_map': maps,
                          'patterns': frozenset(patterns), 'reference_swath': first_swath}
    delta_guard, delta_suppr = _number(instrument, 'deltaTGuard1'), _number(instrument, 'deltaTSuppr')
    if delta_guard < 0 or delta_suppr < 0:
        _error('Negative instrument calibration timing constant')
    paths = (ins_path, pp1_path)
    inputs = tuple({'path': str(p), 'size_bytes': p.stat().st_size,
                    'sha256': sha256_file(p, cancelled=cancelled), 'role': role}
                   for p,role in zip(paths, ('AUX_INS', 'AUX_PP1')))
    return CalibrationAuxiliary(platform, product_id, channels, timelines, delta_guard, delta_suppr,
        _number(instrument, 'deltaTXLatch'), replica_source, pg_source, thresholds, paths, inputs)
