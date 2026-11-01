"""Exact local complex sample comparisons for SAFE and SNAP products."""
from __future__ import annotations

from pathlib import Path

from .transfer import IntegrityError, file_sha256


def _envi(path, *, allow_float32=False):
    import numpy as np
    header = path.with_suffix('.hdr')
    if header.is_symlink() or not header.is_file() or header.stat().st_size > 65536:
        raise IntegrityError('Missing, oversized or symlink ENVI header')
    text = header.read_text(encoding='utf-8')
    if not text.startswith('ENVI'):
        raise IntegrityError('Expected ENVI header')
    fields = {}
    for line in text.splitlines()[1:]:
        if '=' not in line:
            continue
        key, value = [part.strip() for part in line.split('=', 1)]
        if key in fields:
            raise IntegrityError('Duplicate ENVI header field')
        fields[key] = value
    try:
        shape = (int(fields['lines']), int(fields['samples']))
        order = int(fields['byte order'])
        if (fields['data type'] not in ({'2','4'} if allow_float32 else {'2'}) or fields['bands'] != '1'
                or fields['interleave'].lower() != 'bsq' or fields['header offset'] != '0'
                or order not in (0, 1) or min(shape) <= 0 or shape[1] > 131072
                or shape[0] * shape[1] > 512_000_000):
            raise ValueError
        for name, expected in [('data gain values', 1.0), ('data offset values', 0.0)]:
            if name in fields and float(fields[name].strip('{} ')) != expected:
                raise ValueError
    except (KeyError, ValueError):
        raise IntegrityError('Only unscaled single-band signed-int16 ENVI is supported') from None
    kind = 'i2' if fields['data type'] == '2' else 'f4'
    itemsize = 2 if kind == 'i2' else 4
    if path.is_symlink() or not path.is_file() or path.stat().st_size != shape[0] * shape[1] * itemsize:
        raise IntegrityError('ENVI band size does not match header')
    return np.memmap(path, dtype=('<' if order == 0 else '>') + kind, mode='r', shape=shape), header


def compare_safe_snap_split_samples(tiff: Path, i_band: Path, q_band: Path, *, target_stage='split') -> dict:
    """Stream every int16 I/Q row without decoding the whole TIFF into RAM."""
    import numpy as np
    import tifffile
    if target_stage not in {'split', 'orbit'}:
        raise IntegrityError('Sample equality supports only declared split or orbit target stages')
    paths = [Path(tiff), Path(i_band), Path(q_band)]
    if any(p.is_symlink() or not p.is_file() for p in paths):
        raise IntegrityError('Missing or symlink sample input')
    i, ih = _envi(paths[1])
    q, qh = _envi(paths[2])
    paths += [ih, qh]
    fingerprints = [(p.stat().st_size, p.stat().st_mtime_ns) for p in paths]
    if i.shape != q.shape:
        raise IntegrityError('I/Q band dimensions disagree')
    mismatches = 0
    first = None
    with tifffile.TiffFile(paths[0]) as product, paths[0].open('rb') as stream:
        if len(product.pages) != 1:
            raise IntegrityError('Expected one TIFF page')
        page = product.pages[0]
        if (page.compression != 1 or page.is_tiled or page.rowsperstrip != 1
                or page.sampleformat != 5 or page.bitspersample != 32
                or page.samplesperpixel != 1 or page.shape != i.shape
                or len(page.dataoffsets) != i.shape[0]):
            raise IntegrityError('Expected matching uncompressed row-strip complex-int16 TIFF')
        count = i.shape[1] * 4
        dtype = product.byteorder + 'i2'
        for row, (offset, length) in enumerate(zip(page.dataoffsets, page.databytecounts)):
            if length != count or offset < 0 or offset + length > fingerprints[0][0]:
                raise IntegrityError('Invalid TIFF row extent')
            stream.seek(offset)
            raw = stream.read(length)
            if len(raw) != length:
                raise IntegrityError('Truncated TIFF row')
            samples = np.frombuffer(raw, dtype=dtype).reshape(-1, 2)
            unequal = (samples[:, 0] != i[row]) | (samples[:, 1] != q[row])
            number = int(np.count_nonzero(unequal))
            mismatches += number
            if number and first is None:
                first = {'line': row, 'sample': int(np.flatnonzero(unequal)[0])}
    evidence = {str(p.resolve()): file_sha256(p) for p in paths}
    if fingerprints != [(p.stat().st_size, p.stat().st_mtime_ns) for p in paths]:
        raise IntegrityError('Sample input changed during comparison')
    return {
        'status': f'SAFE_SNAP_{target_stage.upper()}_SAMPLES_EQUAL_NOT_INSAR_READY' if not mismatches
                  else f'SAFE_SNAP_{target_stage.upper()}_SAMPLE_MISMATCH',
        'declared_target_stage': target_stage,
        'scientific_validation': 'NOT_VALIDATED',
        'shape_lines_samples': list(i.shape), 'complex_samples_compared': int(i.size),
        'mismatching_complex_samples': mismatches, 'first_mismatch_zero_based': first,
        'comparison': 'Exact signed-int16 I and Q equality over every stored sample, including invalid support',
        'input_sha256': evidence,
        'limitations': [
            f'Only exact sample equality between the supplied assembled SAFE and supplied {target_stage} bands is compared.',
            'The target stage is caller-declared; sample equality does not verify the processing graph or orbit provenance.',
            'No original parent-SLC equality, co-registration accuracy or downstream phase preservation is proved.',
            'No crop, resampling, gain, offset, tolerance or phase wrapping is applied to make arrays match.',
        ],
    }


def compare_parent_slc_samples(assembled_tiff: Path, parent_slc_tiff: Path) -> dict:
    """Compare exact complex-int16 samples in an assembled SAFE and parent SLC TIFF.

    Inputs are caller-declared and must already represent the same ordered burst
    layout. This function checks stored samples and raster shape, not SAFE identity.
    """
    import numpy as np
    import tifffile

    paths = [Path(assembled_tiff), Path(parent_slc_tiff)]
    if any(path.is_symlink() or not path.is_file() for path in paths):
        raise IntegrityError('Missing or symlink parent-SLC comparison input')
    fingerprints = [(path.stat().st_size, path.stat().st_mtime_ns) for path in paths]
    page_info = []
    for path in paths:
        with tifffile.TiffFile(path) as product:
            if len(product.pages) != 1:
                raise IntegrityError('Expected one complex SLC TIFF page')
            page = product.pages[0]
            shape = tuple(page.shape)
            if (
                page.compression != 1 or page.is_tiled or page.rowsperstrip != 1
                or page.sampleformat != 5 or page.bitspersample != 32
                or page.samplesperpixel != 1 or page.dtype.kind != 'c'
                or page.dtype.itemsize != 8 or len(shape) != 2
                or min(shape) <= 0 or shape[1] > 131072
                or shape[0] * shape[1] > 512_000_000
                or len(page.dataoffsets) != shape[0]
                or len(page.databytecounts) != shape[0]
            ):
                raise IntegrityError('Expected bounded uncompressed row-strip complex-int16 SLC TIFF')
            expected_bytes = shape[1] * 4
            for offset, length in zip(page.dataoffsets, page.databytecounts):
                if length != expected_bytes or offset < 0 or offset + length > fingerprints[len(page_info)][0]:
                    raise IntegrityError('Invalid complex SLC TIFF row extent')
            page_info.append((shape, product.byteorder, tuple(page.dataoffsets), tuple(page.databytecounts)))

    if page_info[0][0] != page_info[1][0]:
        raise IntegrityError('Assembled SAFE and parent SLC TIFF dimensions differ')

    mismatches = 0
    first = None
    with paths[0].open('rb') as assembled_stream, paths[1].open('rb') as parent_stream:
        width = page_info[0][0][1]
        for line, (assembled_row, parent_row) in enumerate(zip(page_info[0][2], page_info[1][2])):
            assembled_stream.seek(assembled_row)
            parent_stream.seek(parent_row)
            assembled_bytes = assembled_stream.read(width * 4)
            parent_bytes = parent_stream.read(width * 4)
            if len(assembled_bytes) != width * 4 or len(parent_bytes) != width * 4:
                raise IntegrityError('Truncated complex SLC TIFF row')
            assembled_values = np.frombuffer(assembled_bytes, dtype=page_info[0][1] + 'i2').reshape(width, 2)
            parent_values = np.frombuffer(parent_bytes, dtype=page_info[1][1] + 'i2').reshape(width, 2)
            unequal = np.any(assembled_values != parent_values, axis=1)
            count = int(np.count_nonzero(unequal))
            mismatches += count
            if count and first is None:
                first = {'line': line, 'sample': int(np.flatnonzero(unequal)[0])}

    evidence = {str(path.resolve()): file_sha256(path) for path in paths}
    if fingerprints != [(path.stat().st_size, path.stat().st_mtime_ns) for path in paths]:
        raise IntegrityError('Parent-SLC comparison input changed during comparison')
    return {
        'status': 'SAMPLE_ARRAYS_EQUAL_IDENTITY_UNVERIFIED' if not mismatches else 'SAMPLE_ARRAY_MISMATCH',
        'scientific_validation': 'NOT_VALIDATED',
        'shape_lines_samples': list(page_info[0][0]),
        'complex_samples_compared': int(page_info[0][0][0] * page_info[0][0][1]),
        'mismatching_complex_samples': mismatches,
        'first_mismatch_zero_based': first,
        'comparison': 'Exact signed-int16 I/Q component equality after byte-order normalization, including invalid-support samples',
        'input_sha256': evidence,
        'limitations': [
            'Input roles and independent SAFE identity are caller-declared and are not established by this TIFF-only comparison.',
            'Byte-identical TIFFs can be duplicate copies of the same assembled SAFE rather than an independent parent SLC.',
            'Orbit, polarization and ordered burst-layout equivalence must be established separately.',
            'Sample equality does not establish geolocation accuracy, continuity across slices, phase quality or InSAR readiness.',
            'No crop, resampling, gain, offset, tolerance or phase wrapping is applied.',
        ],
    }


def compare_assembled_to_burst_sources(assembled_tiff: Path, burst_tiffs: list[Path]) -> dict:
    """Stream source burst TIFFs against their concatenated assembled SAFE raster.

    This verifies sample preservation from the supplied burst files. It does not
    authenticate their provider lineage or establish full parent-SLC equality.
    """
    import numpy as np
    import tifffile

    assembled = Path(assembled_tiff)
    sources = [Path(path) for path in burst_tiffs]
    paths = [assembled, *sources]
    if len(sources) < 1 or len(sources) > 64 or len({p.resolve() for p in paths}) != len(paths):
        raise IntegrityError('Expected 1-64 distinct burst source TIFFs')
    if any(path.is_symlink() or not path.is_file() for path in paths):
        raise IntegrityError('Missing or symlink burst-source comparison input')
    fingerprints = [(path.stat().st_size, path.stat().st_mtime_ns) for path in paths]

    def inspect(path: Path, *, assembled_file: bool):
        with tifffile.TiffFile(path) as product:
            if len(product.pages) != 1:
                raise IntegrityError('Expected one complex TIFF page per input')
            page = product.pages[0]
            shape = tuple(page.shape)
            if (page.sampleformat != 5 or page.bitspersample != 32 or page.samplesperpixel != 1
                    or page.dtype.kind != 'c' or page.dtype.itemsize != 8 or len(shape) != 2
                    or min(shape) <= 0 or shape[1] > 131072 or shape[0] * shape[1] > 512_000_000
                    or page.is_tiled or page.chunks[1] != shape[1]
                    or page.compression not in (1, 5, 8, 32946, 50000)):
                raise IntegrityError('Expected bounded single-band complex-int16 strip TIFF')
            if assembled_file:
                if (page.compression != 1 or page.rowsperstrip != 1
                        or len(page.dataoffsets) != shape[0] or len(page.databytecounts) != shape[0]):
                    raise IntegrityError('Assembled SAFE TIFF must be uncompressed one-row strips')
                if any(length != shape[1] * 4 or offset < 0 or offset + length > path.stat().st_size
                       for offset, length in zip(page.dataoffsets, page.databytecounts)):
                    raise IntegrityError('Invalid assembled SAFE TIFF row extent')
            else:
                if (page.rowsperstrip <= 0 or page.rowsperstrip > 32
                        or len(page.dataoffsets) != len(page.databytecounts)
                        or len(page.dataoffsets) != (shape[0] + page.rowsperstrip - 1) // page.rowsperstrip):
                    raise IntegrityError('Burst-source TIFF strips exceed the 32-row memory bound')
                if any(offset < 0 or length <= 0 or offset + length > path.stat().st_size
                       for offset, length in zip(page.dataoffsets, page.databytecounts)):
                    raise IntegrityError('Invalid burst-source TIFF strip extent')
            return (shape, product.byteorder, page.rowsperstrip,
                    tuple(page.dataoffsets), tuple(page.databytecounts))

    assembled_shape, assembled_byteorder, _, assembled_offsets, _ = inspect(assembled, assembled_file=True)
    source_pages = []
    total_rows = 0
    total_samples = 0
    for source in sources:
        shape, _byteorder, rows_per_strip, _offsets, _counts = inspect(source, assembled_file=False)
        if shape[1] != assembled_shape[1]:
            raise IntegrityError('Burst source and assembled SAFE widths differ')
        source_pages.append((source, shape, rows_per_strip))
        total_rows += shape[0]
        total_samples += shape[0] * shape[1]
        if total_samples > 512_000_000:
            raise IntegrityError('Burst-source sample total exceeds the 512-million sample bound')
    if total_rows != assembled_shape[0]:
        raise IntegrityError('Burst-source line totals do not match assembled SAFE height')

    mismatches = 0
    first = None
    assembled_row = 0
    with assembled.open('rb') as assembled_stream:
        for source, shape, _rows_per_strip in source_pages:
            with tifffile.TiffFile(source) as product:
                page = product.pages[0]
                for data, _index, segment_shape in page.segments(maxworkers=1):
                    if data is None or len(segment_shape) != 4 or segment_shape[0] != 1 or segment_shape[3] != 1:
                        raise IntegrityError('Unsupported or sparse burst-source TIFF strip')
                    rows = segment_shape[1]
                    if (rows <= 0 or rows > 32 or segment_shape[2] != shape[1]
                            or assembled_row + rows > assembled_shape[0]
                            or np.asarray(data).size != rows * shape[1]):
                        raise IntegrityError('Invalid burst-source TIFF strip shape')
                    decoded = np.asarray(data).reshape(rows, shape[1])
                    real, imag = decoded.real, decoded.imag
                    if (not np.all(np.isfinite(real)) or not np.all(np.isfinite(imag))
                            or np.any(real != np.rint(real)) or np.any(imag != np.rint(imag))
                            or np.any(real < -32768) or np.any(real > 32767)
                            or np.any(imag < -32768) or np.any(imag > 32767)):
                        raise IntegrityError('Burst-source samples are not exact signed-int16 I/Q')
                    components = np.stack((real, imag), axis=-1).astype(np.int16)
                    for local_row in range(rows):
                        offset = assembled_offsets[assembled_row]
                        assembled_stream.seek(offset)
                        raw = assembled_stream.read(assembled_shape[1] * 4)
                        if len(raw) != assembled_shape[1] * 4:
                            raise IntegrityError('Truncated assembled SAFE TIFF row')
                        stored = np.frombuffer(raw, dtype=assembled_byteorder + 'i2').reshape(-1, 2)
                        unequal = np.any(stored != components[local_row], axis=1)
                        count = int(np.count_nonzero(unequal))
                        mismatches += count
                        if count and first is None:
                            first = {'line': assembled_row, 'sample': int(np.flatnonzero(unequal)[0]),
                                     'source_tiff': str(source.resolve())}
                        assembled_row += 1

    if assembled_row != assembled_shape[0]:
        raise IntegrityError('Burst-source decoded lines do not cover assembled SAFE height')

    evidence = {str(path.resolve()): file_sha256(path) for path in paths}
    if fingerprints != [(path.stat().st_size, path.stat().st_mtime_ns) for path in paths]:
        raise IntegrityError('Burst-source comparison input changed during comparison')
    return {
        'status': ('BURST_SOURCE_SAMPLES_EQUAL_NOT_PARENT_SLC_VALIDATION' if not mismatches
                   else 'BURST_SOURCE_SAMPLE_MISMATCH'),
        'scientific_validation': 'NOT_VALIDATED',
        'shape_lines_samples': list(assembled_shape),
        'burst_source_count': len(sources),
        'complex_samples_compared': int(assembled_shape[0] * assembled_shape[1]),
        'mismatching_complex_samples': mismatches,
        'first_mismatch_zero_based': first,
        'comparison': 'Exact signed-int16 I/Q sample preservation from ordered supplied burst TIFFs to assembled SAFE',
        'input_sha256': evidence,
        'limitations': [
            'The caller supplies the burst order; source TIFF lineage and provider authenticity are not verified.',
            'This checks assembly sample preservation only, not original parent-SLC equality or SAFE identity.',
            'No geolocation, phase quality, cross-slice continuity or InSAR readiness is validated.',
        ],
    }
