"""Explicitly synthetic SAFE fixtures. Never imported by production code.

The XML follows the public Sentinel-1 level-1 product layout. These are not
provider acquisitions and must not be used as evidence of real scene accuracy.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import math
import struct
import xml.etree.ElementTree as ET

import numpy as np
import tifffile

C = 299792458.0
DEFAULT_TIME = datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp()


def utc(t):
    return datetime.fromtimestamp(float(t), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")


def synthetic_orbit(start_time=DEFAULT_TIME, *, offset=(0., 0., 0.)):
    """Circular illustrative ECEF ephemeris; not a physical Earth-orbit propagator."""
    seconds = np.arange(-80., 81., 10.)
    angular_rate = 2 * np.pi / 6000
    theta = seconds * angular_rate
    radius, inc = 7078137., np.radians(98.)
    pos = radius * np.column_stack([np.cos(theta), np.sin(theta) * np.cos(inc), np.sin(theta) * np.sin(inc)])
    vel = radius * angular_rate * np.column_stack([-np.sin(theta), np.cos(theta) * np.cos(inc), np.cos(theta) * np.sin(inc)])
    return start_time + seconds, pos + np.asarray(offset), vel


def _child(root, path, value=None, **attrs):
    node = root
    for part in path.split("/"):
        found = node.find(part)
        if found is None:
            found = ET.SubElement(node, part)
        node = found
    node.attrib.update({k: str(v) for k, v in attrs.items()})
    if value is not None:
        node.text = str(value)
    return node


def write_ci16_tiff(path, array, rows_per_strip=13, byteorder="<", *, bigtiff=False):
    """Small standards-compliant TIFF SampleFormat=5, BitsPerSample=32.

    tifffile can read Sentinel complex-integer strips but does not expose a
    simple writer for them. This fixture writer emits only the required tags.
    """
    if bigtiff:
        raise ValueError("Fixture writer supports classic TIFF only")
    a = np.asarray(array)
    height, width = a.shape
    iq = np.empty((height, width, 2), dtype=byteorder + "i2")
    iq[..., 0] = np.rint(a.real).astype(np.int16)
    iq[..., 1] = np.rint(a.imag).astype(np.int16)
    strip_bytes = [iq[s:s + rows_per_strip].tobytes() for s in range(0, height, rows_per_strip)]
    n = len(strip_bytes)
    # 11 IFD entries; external strip arrays precede image bytes.
    entry_count, ifd_offset = 11, 8
    extra_start = ifd_offset + 2 + entry_count * 12 + 4
    arrays_size = 8 * n if n > 1 else 0
    image_start = extra_start + arrays_size
    offsets, cursor = [], image_start
    for chunk in strip_bytes:
        offsets.append(cursor)
        cursor += len(chunk)
    tags = [
        (256, 4, 1, width), (257, 4, 1, height), (258, 3, 1, 32),
        (259, 3, 1, 1), (262, 3, 1, 1),
        (273, 4, n, offsets[0] if n == 1 else extra_start),
        (277, 3, 1, 1), (278, 4, 1, rows_per_strip),
        (279, 4, n, len(strip_bytes[0]) if n == 1 else extra_start + n * 4),
        (284, 3, 1, 1), (339, 3, 1, 5),
    ]
    with Path(path).open("wb") as file:
        file.write(b"II" if byteorder == "<" else b"MM")
        file.write(struct.pack(byteorder + "HI", 42, ifd_offset))
        file.write(struct.pack(byteorder + "H", entry_count))
        for tag, dtype, count, value in tags:
            file.write(struct.pack(byteorder + "HHI", tag, dtype, count))
            if dtype == 3 and count == 1:
                file.write(struct.pack(byteorder + "H", value) + b"\0\0")
            else:
                file.write(struct.pack(byteorder + "I", value))
        file.write(struct.pack(byteorder + "I", 0))
        if n > 1:
            file.write(struct.pack(byteorder + str(n) + "I", *offsets))
            file.write(struct.pack(byteorder + str(n) + "I", *map(len, strip_bytes)))
        for chunk in strip_bytes:
            file.write(chunk)


def make_safe(directory, data=None, *, start_time=DEFAULT_TIME, lines=64, samples=80,
              burst_count=1, burst_overlap=8, azimuth_interval=.002, starting_range=850000.,
              range_pixel_spacing=20., steering_rate=.979, fm_rate=-2300., doppler=0.,
              platform="S1A", swath="IW2", polarization="VV", relative_orbit=88,
              absolute_orbit=None,
              direction="ASCENDING", ipf_version="003.80", encoding="cf64",
              first_valid=None, last_valid=None, orbit=None, orbit_offset=(0., 0., 0.),
              polynomial_style="modern", rows_per_strip=13):
    """Create an unmistakably synthetic SAFE; return its path.

    data is complex (lines,samples) or (bursts,lines,samples). If absent, explicit
    unit-test complex data are generated deterministically. start_time is UTC
    POSIX seconds. steering_rate is degrees/s as recorded in SAFE XML.
    """
    if data is None:
        row, col = np.indices((lines, samples))
        data = np.exp(1j * (.07 * row + .03 * col)).astype(np.complex64)
        data = np.broadcast_to(data, (burst_count, lines, samples)).copy()
    else:
        data = np.asarray(data)
        if data.ndim == 2:
            data = data[None]
        if data.ndim != 3:
            raise ValueError("data must be 2D or 3D")
        burst_count, lines, samples = data.shape
    if orbit is None:
        orbit = synthetic_orbit(start_time, offset=orbit_offset)
    if absolute_orbit is None:
        absolute_orbit = 10000 + 175 * round((start_time - DEFAULT_TIME) / (12 * 86400))
    name = f"{platform}_IW_SLC__1SSV_{datetime.fromtimestamp(start_time, timezone.utc):%Y%m%dT%H%M%S}_SYNTHETIC.SAFE"
    base = Path(directory) / name
    (base / "annotation").mkdir(parents=True)
    (base / "measurement").mkdir()
    stem = f"{platform.lower()}-{swath.lower()}-slc-{polarization.lower()}-synthetic-001"
    measurement = base / "measurement" / (stem + ".tiff")
    stacked = data.reshape(burst_count * lines, samples)
    if encoding == "ci16":
        write_ci16_tiff(measurement, stacked, rows_per_strip)
    elif encoding == "ci16_be":
        write_ci16_tiff(measurement, stacked, rows_per_strip, ">")
    else:
        tifffile.imwrite(measurement, stacked.astype(np.complex64), rowsperstrip=rows_per_strip,
                         photometric="minisblack", metadata=None)

    manifest = ET.Element("XFDU", {"version": "1.0", "synthetic_test_fixture": "true"})
    metadata = ET.SubElement(manifest, "metadataSection")
    orbit_meta = ET.SubElement(metadata, "metadataObject", {"ID": "measurementOrbitReference"})
    _child(orbit_meta, "metadataWrap/xmlData/orbitReference/relativeOrbitNumber", relative_orbit, type="start")
    _child(orbit_meta, "metadataWrap/xmlData/orbitReference/extension/orbitProperties/pass", direction)
    processing = ET.SubElement(metadata, "metadataObject", {"ID": "processing"})
    _child(processing, "metadataWrap/xmlData/processing/facility/software", name="Sentinel-1 IPF", version=ipf_version)
    ET.ElementTree(manifest).write(base / "manifest.safe", encoding="utf-8", xml_declaration=True)

    annotation = ET.Element("product", {"synthetic_test_fixture": "true"})
    for tag, value in {"missionId": platform, "productType": "SLC", "polarisation": polarization,
                       "mode": "IW", "swath": swath, "startTime": utc(start_time),
                       "stopTime": utc(start_time + (burst_count * (lines - burst_overlap) + burst_overlap) * azimuth_interval),
                       "absoluteOrbitNumber": absolute_orbit}.items():
        _child(annotation, "adsHeader/" + tag, value)
    for tag, value in {"radarFrequency": 5.405e9, "rangeSamplingRate": C / (2 * range_pixel_spacing),
                       "pass": direction, "azimuthSteeringRate": steering_rate}.items():
        _child(annotation, "generalAnnotation/productInformation/" + tag, value)
    for tag, value in {"numberOfSamples": samples, "numberOfLines": burst_count * lines,
                       "rangePixelSpacing": range_pixel_spacing, "azimuthTimeInterval": azimuth_interval,
                       "slantRangeTime": 2 * starting_range / C}.items():
        _child(annotation, "imageAnnotation/imageInformation/" + tag, value)
    orbits = _child(annotation, "generalAnnotation/orbitList", count=len(orbit[0]))
    for time, position, velocity in zip(*orbit):
        state = ET.SubElement(orbits, "orbit")
        _child(state, "time", utc(time))
        _child(state, "frame", "Earth Fixed")
        for i, axis in enumerate("xyz"):
            _child(state, "position/" + axis, position[i])
            _child(state, "velocity/" + axis, velocity[i])
    fm_parent = _child(annotation, "generalAnnotation/azimuthFmRateList", count=burst_count)
    dc_parent = _child(annotation, "dopplerCentroid/dcEstimateList", count=burst_count)
    _child(annotation, "swathTiming/linesPerBurst", lines)
    _child(annotation, "swathTiming/samplesPerBurst", samples)
    bursts = _child(annotation, "swathTiming/burstList", count=burst_count)
    for i in range(burst_count):
        time = start_time + i * (lines - burst_overlap) * azimuth_interval
        burst = ET.SubElement(bursts, "burst")
        _child(burst, "azimuthTime", utc(time))
        _child(burst, "azimuthAnxTime", 1000 + i * (lines - burst_overlap) * azimuth_interval)
        _child(burst, "sensingTime", utc(time))
        first = np.zeros(lines, dtype=int) if first_valid is None else np.asarray(first_valid)
        last = np.full(lines, samples - 1, dtype=int) if last_valid is None else np.asarray(last_valid)
        if first.ndim == 2:
            first = first[i]
        if last.ndim == 2:
            last = last[i]
        _child(burst, "firstValidSample", " ".join(map(str, first)), count=lines)
        _child(burst, "lastValidSample", " ".join(map(str, last)), count=lines)
        fm = ET.SubElement(fm_parent, "azimuthFmRate")
        _child(fm, "azimuthTime", utc(time + (lines - 1) * azimuth_interval / 2))
        _child(fm, "t0", 2 * starting_range / C)
        if polynomial_style == "legacy":
            for tag, value in {"c0": fm_rate, "c1": 0., "c2": 0.}.items():
                _child(fm, tag, value)
        else:
            _child(fm, "azimuthFmRatePolynomial", f"{fm_rate} 0 0")
        dc = ET.SubElement(dc_parent, "dcEstimate")
        _child(dc, "azimuthTime", utc(time + (lines - 1) * azimuth_interval / 2))
        _child(dc, "t0", 2 * starting_range / C)
        _child(dc, "dataDcPolynomial", f"{doppler} 0 0")
    ET.ElementTree(annotation).write(base / "annotation" / (stem + ".xml"), encoding="utf-8", xml_declaration=True)
    return base


def make_eof(path, orbit=None, *, mission="Sentinel-1A", file_type="AUX_POEORB", start_time=DEFAULT_TIME):
    if orbit is None:
        orbit = synthetic_orbit(start_time)
    root = ET.Element("Earth_Explorer_File")
    _child(root, "Earth_Explorer_Header/Fixed_Header/Mission", mission)
    _child(root, "Earth_Explorer_Header/Fixed_Header/File_Type", file_type)
    parent = _child(root, "Data_Block/List_of_OSVs", count=len(orbit[0]))
    for time, position, velocity in zip(*orbit):
        state = ET.SubElement(parent, "OSV")
        _child(state, "UTC", "UTC=" + utc(time))
        for i, axis in enumerate("XYZ"):
            _child(state, axis, position[i], unit="m")
            _child(state, "V" + axis, velocity[i], unit="m/s")
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return Path(path)
