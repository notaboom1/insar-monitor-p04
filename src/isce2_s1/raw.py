"""Streaming Sentinel-1 A/B/C/D Level-0 instrument packet decoding.

Packet descriptions and quantization tables are pinned Apache-2.0 s1isp code.
No account, download, subprocess or external decoder is used at runtime.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
import math

import numpy as np

from .errors import ProcessingError
from .runtime import check_cancelled
from ._vendor.s1isp.constants import SYNC_MARKER
from ._vendor.s1isp.descriptors import PrimaryHeader, SecondaryHeaderS1AB, SecondaryHeaderS1CD
from ._vendor.s1isp.udf import decode_ud


GPS_EPOCH = datetime(1980, 1, 6, tzinfo=timezone.utc).timestamp()
_UTC_OFFSETS = [('2014-01-01T00:00:00+00:00', 16),
                ('2015-07-01T00:00:00+00:00', 17),
                ('2017-01-01T00:00:00+00:00', 18)]
_UTC_VALID_UNTIL = datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()
S1AB_LATCH_TO_TX_SECONDS = 1.439e-6


def gps_to_utc(seconds, *, gps_utc_offset_seconds=None):
    """Convert the Sentinel-1 GPS timestamp with an explicit leap-table bound.

    Bundled offsets cover the mission through 2026, checked against IERS
    Bulletin C 72. Later data require a supplied current GPS-UTC offset.
    Leap-second instants themselves are rejected because POSIX cannot encode 60s.
    """
    seconds = float(seconds)
    if not math.isfinite(seconds) or seconds < 0:
        raise ProcessingError('RAW_TIME', 'Invalid GPS timestamp')
    if gps_utc_offset_seconds is not None:
        offset = gps_utc_offset_seconds
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 100:
            raise ProcessingError('RAW_TIME', 'GPS-UTC offset must be an explicit integer second count')
        return GPS_EPOCH + seconds - offset
    result = None
    for date, offset in _UTC_OFFSETS:
        boundary = datetime.fromisoformat(date).timestamp()
        threshold = boundary - GPS_EPOCH + offset
        if offset > 16 and threshold-1 <= seconds < threshold:
            raise ProcessingError('RAW_LEAP_SECOND', 'Acquisition crosses a UTC leap second')
        if seconds >= threshold:
            result = GPS_EPOCH + seconds - offset
    if result is None or result >= _UTC_VALID_UNTIL:
        raise ProcessingError('RAW_LEAP_TABLE_EXPIRED', 'Supply a verified GPS-UTC offset for this acquisition date')
    return result


@dataclass(frozen=True)
class RawSelection:
    swath_number: int | None = None
    rx_channel: int | None = None
    first_packet: int = 0
    stop_packet: int | None = None
    signal_type: int | None = 0

    def validate(self):
        for name in ('swath_number', 'rx_channel', 'first_packet', 'stop_packet', 'signal_type'):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
                raise ProcessingError('RAW_SELECTION', name+' must be a nonnegative integer')
        if self.stop_packet is not None and self.stop_packet <= self.first_packet:
            raise ProcessingError('RAW_SELECTION', 'stop_packet must exceed first_packet')

    def matches(self, packet):
        return (packet.index >= self.first_packet
                and (self.stop_packet is None or packet.index < self.stop_packet)
                and (self.swath_number is None or packet.swath_number == self.swath_number)
                and (self.rx_channel is None or packet.rx_channel == self.rx_channel)
                and (self.signal_type is None or packet.signal_type == self.signal_type))


@dataclass(frozen=True)
class RawPacket:
    index: int
    offset: int
    length: int
    primary: object
    secondary: object
    samples: np.ndarray | None = None

    @property
    def configuration(self):
        return self.secondary.radar_configuration_support

    @property
    def signal_type(self):
        return int(self.configuration.ses.signal_type)

    @property
    def swath_number(self):
        return int(self.configuration.ses.swath_number)

    @property
    def rx_channel(self):
        return int(self.secondary.fixed_ancillary_data.rx_channel_id)

    @property
    def sample_count(self):
        return 2*int(self.secondary.radar_sample_count.number_of_quads)

    @property
    def sample_rate(self):
        return float(self.configuration.get_range_decimation_info().sampling_frequency)

    @property
    def gps_time(self):
        datation = self.secondary.datation
        return float(datation.coarse_time) + datation.get_fine_time_sec()

    @property
    def pri_count(self):
        return int(self.secondary.counters.pri_count)

    @property
    def data_take_id(self):
        return int(self.secondary.fixed_ancillary_data.data_take_id)

    def timing(self, *, gps_utc_offset_seconds=None, datation_reference='instrument_latch',
               pri_span_seconds=None, instrument_latch_to_tx_seconds=None):
        """Transmit UTC and start fast-time delay relative to transmit start.

        ESA DAD 2.5 section 9.23.2 states that the instrument tag is a latch
        before the current PRI's transmit edge, offset by 1.439 microseconds
        for S1A/B. ``pri_span_seconds`` must be the sum of the actual preceding
        RANK PRI intervals. It is mandatory for nonzero rank; assuming current
        PRI*rank would mis-time echoes across a PRI parameter change.

        Prefer iter_resolved_pulses, which also resolves the originating TX
        waveform and derives transmit UTC from its own packet's annotation.
        Research conventions are explicit alternatives, never inferred from
        image alignment. The decimation transient belongs to fast-time delay.
        """
        cfg = self.configuration
        utc = gps_to_utc(self.gps_time, gps_utc_offset_seconds=gps_utc_offset_seconds)
        if pri_span_seconds is None:
            if cfg.rank:
                raise ProcessingError('RAW_PRI_HISTORY', 'A nonzero RANK requires the actual preceding PRI interval history')
            pri_span_seconds = 0.
        span = float(pri_span_seconds)
        if not math.isfinite(span) or span < 0:
            raise ProcessingError('RAW_PRI_HISTORY', 'PRI span must be finite and nonnegative')
        delay = span + cfg.get_swst_sec()
        if datation_reference == 'instrument_latch':
            if instrument_latch_to_tx_seconds is None:
                if not isinstance(self.secondary, SecondaryHeaderS1AB):
                    raise ProcessingError('RAW_INSTRUMENT_TIMING', 'Provide a verified S1C/D latch-to-transmit offset')
                instrument_latch_to_tx_seconds = S1AB_LATCH_TO_TX_SECONDS
            latch = float(instrument_latch_to_tx_seconds)
            if not math.isfinite(latch):
                raise ProcessingError('RAW_INSTRUMENT_TIMING', 'Latch-to-transmit offset must be explicit finite seconds')
            transmit = utc-span+latch
        elif datation_reference == 'receive_window_start':
            transmit = utc-delay
        elif datation_reference == 'transmit_start':
            transmit = utc
        else:
            raise ProcessingError('RAW_DATATION', 'Unknown packet datation convention')
        return transmit, delay + cfg.get_delta_t_suppr_sec()

    def identity(self):
        cfg = self.configuration
        return {'packet_index':self.index, 'file_offset':self.offset, 'packet_length':self.length,
                'swath_number':self.swath_number, 'rx_channel':self.rx_channel,
                'signal_type':self.signal_type, 'sample_count':self.sample_count,
                'sample_rate_hz':self.sample_rate, 'gps_time_seconds':self.gps_time,
                'polarization_code':int(cfg.sas.polarization),
                'mode_code':int(self.secondary.fixed_ancillary_data.ecc_num),
                'data_take_id':int(self.secondary.fixed_ancillary_data.data_take_id),
                'pri_count':self.pri_count,
                'pri_seconds':float(cfg.get_pri_sec()),
                'swst_seconds':float(cfg.get_swst_sec()), 'rank':int(cfg.rank),
                'dynamic_parameter_swap':bool(cfg.ses.swap),
                'chirp_rate_hz_per_second':float(cfg.get_tx_ramp_rate_hz_per_sec()),
                'chirp_start_frequency_hz':float(cfg.get_tx_pulse_start_freq_hz()),
                'pulse_length_seconds':float(cfg.get_tx_pulse_length_sec()),
                'baq_mode':int(cfg.baq_mode)}


def iter_raw_packets(path, *, platform, selection=None, decode=True,
                     maximum_packets=2_000_000, reject_error_flags=True, cancelled=None):
    """Yield selected packets while bounding memory to one packet at a time."""
    if platform not in {'S1A','S1B','S1C','S1D'}:
        raise ProcessingError('RAW_PLATFORM', 'Explicit S1A/S1B/S1C/S1D platform is required')
    if isinstance(maximum_packets, bool) or not isinstance(maximum_packets, int) or maximum_packets < 1:
        raise ProcessingError('RAW_LIMIT', 'maximum_packets must be positive')
    if selection is not None:
        if not isinstance(selection, RawSelection):
            raise ProcessingError('RAW_SELECTION', 'selection must be RawSelection')
        selection.validate()
    header_class = SecondaryHeaderS1AB if platform in {'S1A','S1B'} else SecondaryHeaderS1CD
    with Path(path).open('rb') as stream:
        index = 0
        while True:
            check_cancelled(cancelled)
            if selection is not None and selection.stop_packet is not None and index >= selection.stop_packet:
                return
            offset = stream.tell()
            initial = stream.read(6)
            if not initial:
                return
            if index >= maximum_packets:
                raise ProcessingError('RAW_LIMIT', 'Packet count exceeds the explicit limit')
            if len(initial) != 6:
                raise ProcessingError('RAW_TRUNCATED', 'Incomplete primary header')
            try:
                primary = PrimaryHeader.frombytes(initial)
                size = int(primary.packet_data_length)+1
                if (primary.packet_version_number != 0 or primary.packet_type != 0
                        or not primary.secondary_header_flag or size < 62):
                    raise ValueError('Invalid CCSDS science packet header')
                data = stream.read(size)
                if len(data) != size:
                    raise ProcessingError('RAW_TRUNCATED', 'Incomplete packet body')
                secondary = header_class.frombytes(data[:62])
                if secondary.fixed_ancillary_data.sync_marker != SYNC_MARKER:
                    raise ValueError('Invalid Sentinel-1 sync marker')
                packet = RawPacket(index, offset, size+6, primary, secondary)
                chosen = selection is None or selection.matches(packet)
                if chosen and reject_error_flags and secondary.radar_configuration_support.error_flag:
                    raise ProcessingError('RAW_ERROR_FLAG', 'Selected packet has its instrument error flag set')
                if chosen and decode:
                    cfg = packet.configuration
                    nq = secondary.radar_sample_count.number_of_quads
                    if not 0 < nq <= 65535:
                        raise ValueError('Invalid number of quads')
                    samples = decode_ud(data[62:], nq, cfg.baq_mode,
                        secondary.fixed_ancillary_data.test_mode,
                        blocksize=cfg.get_baq_block_len_samples()//2)
                    if samples.shape != (2*nq,) or not np.all(np.isfinite(samples)):
                        raise ValueError('Invalid decoded sample array')
                    # SWAP is a dynamic-parameter update flag, not an I/Q swap
                    # (packet protocol 3.2.5.14.4). Every packet keeps its own
                    # current PRI/SWST/ramp/sample-rate parameters.
                    packet = RawPacket(index, offset, size+6, primary, secondary, samples)
            except ProcessingError:
                raise
            except (ValueError, TypeError, IndexError, KeyError, AssertionError, RuntimeError) as exc:
                raise ProcessingError('RAW_PACKET_INVALID', f'Packet {index}: {exc}') from exc
            if chosen:
                yield packet
            index += 1


@dataclass(frozen=True)
class ResolvedRawPulse:
    """An echo packet linked to the actual earlier transmitting PRI."""
    packet: RawPacket
    transmit_packet: RawPacket
    transmit_time: float
    delay_start: float
    pri_span_seconds: float


def iter_resolved_pulses(path, *, platform, selection=None, maximum_packets=2_000_000,
                        gps_utc_offset_seconds=None, datation_reference='instrument_latch',
                        instrument_latch_to_tx_seconds=None, cancelled=None):
    """Resolve waveform and precise fast-time history across all received PRIs.

    Packet specification sections 3.2.5.6-8 assign TXPRR/TXPSF/TXPL to the
    transmitting pulse in the header's CURRENT PRI. An echo in PRI k comes from
    k-RANK. A bounded history therefore includes unselected swaths, channels and
    packet types. It is keyed by data take and modulo-2**32 PRI counter, never
    by the selected echo index. Missing/contradictory history raises explicitly.

    Header PRI intervals determine fast-time delay with oscillator-clock
    precision. Coarse/fine tags are quantized at 2**-16 seconds, so subtracting
    two tags is only a consistency check, not a fast-time delay measurement.
    Latch timestamps and nominal latch offset establish absolute orbit time.
    S1C/D require a caller-supplied latch offset because the bundled value was
    verified for the S1A/B instrument specification.
    """
    selection = RawSelection() if selection is None else selection
    selection.validate()
    if datation_reference not in {'instrument_latch', 'receive_window_start', 'transmit_start'}:
        raise ProcessingError('RAW_DATATION', 'Unknown packet datation convention')
    if instrument_latch_to_tx_seconds is None:
        if datation_reference == 'instrument_latch' and platform not in {'S1A', 'S1B'}:
            raise ProcessingError('RAW_INSTRUMENT_TIMING', 'Provide a verified S1C/D latch-to-transmit offset')
        instrument_latch_to_tx_seconds = S1AB_LATCH_TO_TX_SECONDS
    if not math.isfinite(float(instrument_latch_to_tx_seconds)):
        raise ProcessingError('RAW_INSTRUMENT_TIMING', 'Latch-to-transmit offset must be finite seconds')
    history = OrderedDict()
    last_take = last_pri = None
    # Read history before first selected echo, but never past its stop bound.
    scan = RawSelection(stop_packet=selection.stop_packet, signal_type=None)
    for packet in iter_raw_packets(path, platform=platform, selection=scan, decode=False,
            maximum_packets=maximum_packets, reject_error_flags=False, cancelled=cancelled):
        check_cancelled(cancelled)
        take, pri = packet.data_take_id, packet.pri_count
        if take != last_take:
            history.clear()
            last_take, last_pri = take, None
        if last_pri is not None:
            jump = (pri-last_pri) & 0xffffffff
            if jump >= 2**31:
                raise ProcessingError('RAW_PRI_ORDER', 'PRI counters moved backwards within a data take')
        key = (take, pri)
        if key in history:
            previous = history[key]
            old, new = previous.configuration, packet.configuration
            signature = lambda p, c: (p.gps_time, c.pri, c.tx_ramp_rate,
                c.tx_pulse_start_freq, c.tx_pulse_length, bool(c.error_flag))
            if signature(previous, old) != signature(packet, new):
                raise ProcessingError('RAW_PRI_AMBIGUOUS', 'Packets with the same data-take/PRI key disagree on transmit timing or waveform')
        else:
            history[key] = packet
        last_pri = pri
        while len(history) > 64:
            history.popitem(last=False)
        if not selection.matches(packet):
            continue
        rank = int(packet.configuration.rank)
        required = [(take, (pri-offset) & 0xffffffff) for offset in range(rank, -1, -1)]
        if any(item not in history for item in required):
            raise ProcessingError('RAW_PRI_HISTORY',
                f'Echo packet {packet.index} requires complete PRI history through RANK={rank}; include preceding metadata packets')
        chain = [history[item] for item in required]
        if any(p.configuration.error_flag for p in chain):
            raise ProcessingError('RAW_ERROR_FLAG', 'Echo or its transmitting PRI history has an instrument error flag')
        intervals = [p.configuration.get_pri_sec() for p in chain[:-1]]
        if any(not math.isfinite(value) or value <= 0 for value in intervals):
            raise ProcessingError('RAW_PRI_INTERVAL', 'Preceding PRI intervals must be finite and positive')
        span = math.fsum(intervals)
        origin = chain[0]
        transmit, delay = packet.timing(gps_utc_offset_seconds=gps_utc_offset_seconds,
            datation_reference=datation_reference, pri_span_seconds=span,
            instrument_latch_to_tx_seconds=instrument_latch_to_tx_seconds)
        if datation_reference != 'transmit_start':
            # Validate each adjacent interval so opposite timing errors cannot
            # cancel over a rank window. Timestamp quantization is explicit.
            for first, second, expected in zip(chain[:-1], chain[1:], intervals):
                actual = second.gps_time-first.gps_time
                if datation_reference == 'receive_window_start':
                    actual -= second.configuration.get_swst_sec()-first.configuration.get_swst_sec()
                if abs(actual-expected) > 2**-16+1e-6:
                    raise ProcessingError('RAW_PRI_TIMING', 'PRI header intervals disagree with quantized packet datation')
            transmit = gps_to_utc(origin.gps_time, gps_utc_offset_seconds=gps_utc_offset_seconds)
            if datation_reference == 'instrument_latch':
                transmit += float(instrument_latch_to_tx_seconds)
            else:
                transmit -= origin.configuration.get_swst_sec()
        yield ResolvedRawPulse(packet, origin, transmit, delay, span)


def inspect_raw(path, *, platform, maximum_packets=2_000_000, cancelled=None):
    groups = {}
    count = 0
    for packet in iter_raw_packets(path, platform=platform, decode=False,
                                   maximum_packets=maximum_packets, cancelled=cancelled):
        identity = packet.identity()
        key = (packet.swath_number, packet.rx_channel, packet.signal_type,
               identity['polarization_code'], identity['mode_code'])
        if key not in groups:
            groups[key] = {'first':identity, 'count':0}
        groups[key]['count'] += 1
        groups[key]['last'] = identity
        count += 1
    if not count:
        raise ProcessingError('RAW_EMPTY', 'No packets were found')
    return {'kind':'SENTINEL1_RAW_PACKET_INVENTORY','platform':platform,
            'packet_count':count,'groups':list(groups.values()),
            'swath_mapping':'Instrument swath numbers are retained; no assumed IW label mapping'}
