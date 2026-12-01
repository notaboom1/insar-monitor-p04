# RAW focusing: timing, waveform history and validation

`focus_raw` decodes a selected packet aperture, performs linear range matched
filtering and native time-domain backprojection onto an explicit geographic
DEM grid. It runs inside the process. The focus product removes the modelled
geometric propagation phase and must not receive an additional geometric
flattening operation designed for ordinary, unflattened SLCs.

## The actual transmit pulse

The current packet's transmit chirp parameters describe its current PRI. The
echo samples originate from the transmitting PRI `RANK` earlier. The relevant
TX ramp rate, start frequency, duration and pulse identifier must therefore be
resolved by PRI counter, including preceding packets outside the selected
swath or echo subset. See
[S1-IF-ASD-PL-0007 issue 13, sections 3.2.5.6-8 and 3.2.5.14.2](https://sentiwiki.copernicus.eu/__attachments/1673968/S1-IF-ASD-PL-0007%20-%20Sentinel-1%20SAR%20Space%20Packet%20Protocol%20Data%20Unit%202014%20-%2013.0.pdf?inst-v=40689460-a3e3-4c04-ac68-8d50b7f44a8e).

`iter_resolved_pulses` retains bounded metadata history keyed by data-take ID
and the unsigned 32-bit PRI counter. It handles wrap and rejects contradictory,
backward or incomplete history. Selected echo indexing is not a substitute for
the instrument counter. A cut RAW file may lack the necessary preceding
headers; include that prefix. A measured chirp alone cannot establish missing
receive/transmit timing.

## Instrument datation

The detailed algorithm definition distinguishes a coarse receive-time model
from the actual instrument latch before the current transmit edge. For S1A/B,
the documented latch-to-transmit offset is 1.439 microseconds. See
[DI-MPC-IPFDPM 2.5, section 9.23.2, equation 9-74](https://sentiwiki.copernicus.eu/__attachments/1673968/DI-MPC-IPFDPM%20-%20Sentinel-1%20Level%201%20Detailed%20Algorithm%20Definition%202022%20-%202.5.pdf?inst-v=90fb2285-9967-448e-9e12-7dbe0e996e06).

The default `FocusConfig.datation_reference` is `instrument_latch`. Absolute
transmit UTC comes from the resolved transmitting packet's latch time plus the
verified offset. The fast-time origin uses the sum of the actual intervening
PRI header intervals, current SWST and the decimation transient. This handles
PRI changes while echoes are in flight. Subtracting two quantized timestamps
would lose fast-time precision, so timestamp differences are only a consistency
check. Their 2^-16 second quantization remains explicit in provenance.

`FocusConfig.instrument_latch_to_tx_seconds=None` selects the verified A/B
offset. S1C/D focusing requires an explicitly supplied, independently verified
offset; packet decoding for those platforms remains available. Explicit
`receive_window_start` and `transmit_start` conventions are retained for research
inputs. They are not selected by fitting an image to a desired alignment.

## Calibration contract

A supplied calibration dictionary requires non-empty `provenance` and can
contain:

| Field | Operation |
| --- | --- |
| `instrument_gain` | Divide raw complex samples by this scalar or per-pulse complex gain |
| `replica` and `sample_rate_hz` | Use this measured complex transmit replica, at the receiving sample rate |
| `range_delay_bias_seconds` | Add this scalar or per-pulse bias to the captured fast-time origin |
| `transmit_time_bias_seconds` | Add this scalar or per-pulse correction to absolute transmit UTC |
| `range_carrier_hz` | Override the range interpolation carrier, scalar or per-pulse |

Since0.3, `internal_calibration=InternalCalibrationConfig(...)` reconstructs
the measured S1A/B chain directly from calibration packets and original
AUX_INS/AUX_PP1. It is mutually exclusive with the external dictionary.
`calibration_raw_paths` also supports split initial/final calibration files.
The resulting gain, delay, transmit bias, quality and unique replicas are
saved with input/array hashes. See `INTERNAL_CALIBRATION.md`.

The two timing biases affect different quantities. Neither is inferred from
target placement. Calibration values are hashed. Without measured calibration,
the focuser uses nominal resolved header chirps and records the absence of
internal and radiometric calibration. Providing arbitrary gains does not turn
the output into a calibrated backscatter product.

The manifest retains per-pulse transmit time, fast-time origin, sample rate,
range carrier, receive PRI counter and source transmit packet index. This lets
the host audit dynamic parameter transitions. The geometry arrays include a
separate `geometry_valid` flag for the reference zero-Doppler solution.

## Motion and numerical model

The native kernel solves the transmit-to-ground and ground-to-receiver flight
intervals using a straight propagation path, Earth rotation during flight and
a second-order receive orbit approximation. A caller can explicitly request
stop-go processing. Range interpolation uses normalized Lanczos sinc with a
range-carrier correction. The default half-width is 32. The calculation is a
new implementation; it is not claimed to reproduce the complete Sentinel IPF.

Without an antenna configuration, `pulse_count` counts valid interpolation
support and does not establish illumination. With `antenna=AntennaConfig(...)`,
the native operator uses the measured complex AUX_CAL response with actual
attitude/steering support. Unsupported observations do not enter count, signal,
normalization or PSF/RCS sums. AUX-derived radiometry uses the actual accepted
aperture and replica; its local normalization model and IPF-equivalence status
remain explicit. See `RAW_CALIBRATED_API.md` and `ANTENNA_RADIOMETRY.md`.

Physical calibration and numerical tests do not replace an independent
real-scene comparison. Whole-IPF and all-ISCE2 equivalence are not inferred
from completion of the selected RAW workflow.

## Tests performed

`tests/test_raw_focus_integration.py` writes independent synthetic CCSDS/Sentinel
bypass packets, then passes their bytes through the production decoder and
`focus_raw`. It simulates propagation in an inertial frame using an independent
light-path root solution. Cases include transmit chirp changes, PRI changes,
receive sample-rate changes, calibration gain/phase and timing offsets, counter
wrap, earlier metadata from another swath, malformed history, cancellation and
file-map closure on failure.

For the analytic target, the focused central amplitude is checked within 1.5%
and phase within 0.01 radians of the independently simulated target. The
standalone bistatic kernel is also checked against the independent inertial
solver, and its stop-go result is demonstrably different. The existing
`tests/test_raw_focus.py` retains its full-Nyquist interpolation amplitude test
and the three ESA-derived real-packet decoder references.

These establish bounded numerical and protocol properties. Synthetic focusing
and isolated real-packet decoding are not full real-acquisition focusing
validation, Windows execution, or scientific acceptance.
