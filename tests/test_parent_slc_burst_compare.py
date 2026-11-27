from __future__ import annotations

import io
import zipfile
from pathlib import Path

from scripts.compare_parent_slc_bursts import (
    CompareError,
    checked_redirect_target,
    compare_intersection,
    inflate_member,
    make_session,
    MetadataWindow,
    discover_tiff_metadata,
    stream_and_compare,
    member_data_offset,
    fetch_range,
    summarize_completed_products,
    map_probe_products,
    parse_content_range,
    parse_range_size,
    parse_tiff_prefix,
    tiff_directory_offset,
    xml_values,
)


def test_parse_range_size_accepts_closed_and_suffix_ranges_only() -> None:
    assert parse_range_size("bytes=0-15") == 16
    assert parse_range_size("bytes=-65536") == 65536
    assert parse_range_size("bytes=0-") is None
    assert parse_range_size("bytes=0-1,4-5") is None


def test_parse_content_range_accepts_unknown_total_for_initial_zip_ranges() -> None:
    assert parse_content_range("bytes 0-15/*") == (0, 15, None)


def test_directory_offset_detects_tiff_metadata_after_pixels() -> None:
    import struct
    for order, signature in (("<", b"II"), (">", b"MM")):
        header = signature + struct.pack(order + "HI", 42, 1400000000) + bytes(8)
        assert tiff_directory_offset(header) == 1400000000
        header = signature + struct.pack(order + "HHHQ", 43, 8, 0, 5000000000)
        assert tiff_directory_offset(header) == 5000000000


def test_prefix_parser_retains_reason_for_incomplete_directory() -> None:
    import struct
    prefix = bytearray(b"II" + struct.pack("<HI", 42, 1024) + bytes(8))
    diagnostics = {}
    assert parse_tiff_prefix(prefix, diagnostics) is None
    assert diagnostics["parser_error_type"]
    assert diagnostics["parser_error"]


def test_checked_redirect_target_allows_https_asf_s3_and_pinned_cloudfront() -> None:
    assert checked_redirect_target(
        "https://datapool.asf.alaska.edu/file.zip", "https://bucket.s3.us-west-2.amazonaws.com/file.zip?sig=test"
    ).startswith("https://bucket.s3.us-west-2.amazonaws.com/")
    assert checked_redirect_target(
        "https://datapool.asf.alaska.edu/file.zip", "/SLC/SA/other.zip"
    ) == "https://datapool.asf.alaska.edu/SLC/SA/other.zip"
    target = "https://dy4owt9f80bz7.cloudfront.net/file.zip?sig=test"
    assert checked_redirect_target("https://datapool.asf.alaska.edu/file.zip", target) == target


def test_checked_redirect_target_rejects_http_and_untrusted_hosts() -> None:
    for location in (
        "http://bucket.s3.amazonaws.com/file.zip", "https://example.com/file.zip",
        "http://dy4owt9f80bz7.cloudfront.net/file.zip",
        "https://other.cloudfront.net/file.zip",
        "https://dy4owt9f80bz7.cloudfront.net.evil.example/file.zip",
        "https://user:password@dy4owt9f80bz7.cloudfront.net/file.zip",
        "https://dy4owt9f80bz7.cloudfront.net:8443/file.zip",
    ):
        try:
            checked_redirect_target("https://datapool.asf.alaska.edu/file.zip", location)
        except CompareError as exc:
            assert "redirect target" in str(exc)
        else:
            raise AssertionError(f"Unsafe redirect target was accepted: {location}")


def test_cloudfront_redirect_strips_authorization_and_preserves_range(monkeypatch) -> None:
    import asf_search
    import requests

    monkeypatch.setattr(asf_search.ASFSession, "auth_with_token", lambda self, token: self)
    session = make_session("synthetic-test-token", 1024)
    request = requests.Request(
        "GET", "https://dy4owt9f80bz7.cloudfront.net/file.zip",
        headers={"Authorization": "Bearer synthetic-test-token", "Range": "bytes=0-15"},
    ).prepare()
    response = requests.Response()
    response.url = "https://datapool.asf.alaska.edu/file.zip"
    response.request = requests.Request("GET", response.url).prepare()
    session.rebuild_auth(request, response)
    assert "Authorization" not in request.headers
    assert request.headers["Range"] == "bytes=0-15"


def test_compare_intersection_checks_every_complex_iq_sample() -> None:
    source = io.BytesIO(bytes(range(16)))
    target = {
        "parent_start": 100,
        "parent_end": 116,
        "source_start": 0,
        "row_bytes": 8,
        "samples": 2,
        "file_name": "burst.tiff",
        "mismatching_complex_samples": 0,
        "compared_bytes": 0,
        "first_mismatch": None,
    }

    compare_intersection(b"prefix" + bytes(range(16)) + b"suffix", 94, target, source)

    assert target["compared_bytes"] == 16
    assert target["mismatching_complex_samples"] == 0
    assert target["first_mismatch"] is None


def test_compare_intersection_locates_mismatching_complex_sample() -> None:
    source = io.BytesIO(bytes(range(16)))
    altered = bytearray(range(16))
    altered[11] ^= 0x40
    target = {
        "parent_start": 100,
        "parent_end": 116,
        "source_start": 0,
        "row_bytes": 8,
        "samples": 2,
        "file_name": "burst.tiff",
        "mismatching_complex_samples": 0,
        "compared_bytes": 0,
        "first_mismatch": None,
    }

    compare_intersection(b"prefix" + bytes(altered) + b"suffix", 94, target, source)

    assert target["compared_bytes"] == 16
    assert target["mismatching_complex_samples"] == 1
    assert target["first_mismatch"] == {
        "burst_row": 1,
        "sample_in_row": 0,
        "component_bytes_differ": 3,
    }


class _FakeResponse:
    def __init__(self, archive: bytes, range_header: str):
        start, end = map(int, range_header.removeprefix("bytes=").split("-"))
        self.status_code = 206
        self.headers = {"Content-Range": f"bytes {start}-{end}/{len(archive)}"}
        self.content = archive[start:end + 1]

    def close(self) -> None:
        pass


class _FakeRangeSession:
    current_category = "metadata"

    def __init__(self, archive: bytes):
        self.archive = archive

    def get(self, _url, headers, **_kwargs):
        return _FakeResponse(self.archive, headers["Range"])


def test_inflate_member_uses_ranges_and_validates_zip_crc() -> None:
    payload = b"<annotation>burst metadata</annotation>" * 100
    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("S1_TEST.SAFE/annotation/iw2-vv.xml", payload)
    archive_bytes = archive_buffer.getvalue()
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        member = archive.getinfo("S1_TEST.SAFE/annotation/iw2-vv.xml")
    session = _FakeRangeSession(archive_bytes)

    result = inflate_member(session, "https://datapool.asf.alaska.edu/test.zip", len(archive_bytes),
                            member, "metadata", 64 * 1024)

    assert result == payload


def test_inflate_member_refuses_oversized_metadata_before_fetch() -> None:
    info = zipfile.ZipInfo("large.xml")
    info.file_size = 1000
    session = _FakeRangeSession(b"")

    try:
        inflate_member(session, "https://datapool.asf.alaska.edu/test.zip", 0, info,
                       "metadata", 999)
    except CompareError as exc:
        assert "safety limit" in str(exc)
    else:
        raise AssertionError("Oversized XML member was not rejected")


def test_xml_values_reads_full_parent_burst_geometry() -> None:
    xml = b"""<product xmlns=\"urn:test\"><swathTiming><linesPerBurst>1508</linesPerBurst>
    <samplesPerBurst>25820</samplesPerBurst><burstList count=\"3\"><burst/>
    <burst/><burst/></burstList></swathTiming></product>"""

    assert xml_values(xml) == (1508, 25820, 3, 3)


def test_xml_values_rejects_dtd_and_entity_declarations() -> None:
    xml = b"<!DOCTYPE product [<!ENTITY x 'expanded'>]><product/>"

    try:
        xml_values(xml)
    except CompareError as exc:
        assert "DTD or entity" in str(exc)
    else:
        raise AssertionError("DTD/entity declaration was not rejected")


def test_map_probe_products_takes_archive_url_from_probe_inputs() -> None:
    inputs = {
        "products": [{
            "parent_granule_id": "S1_TEST",
            "url": "https://datapool.asf.alaska.edu/SLC/SA/S1_TEST.zip",
            "archive_size_bytes_from_catalogue": 1234,
        }]
    }
    probe = {
        "products": [{
            "parent_granule_id": "S1_TEST",
            "catalogue_archive_size_bytes": 1234,
            "selected_measurement_member": {"name": "test.tiff"},
        }]
    }

    assert map_probe_products(inputs, probe)["S1_TEST"]["url"] == inputs["products"][0]["url"]


def _trailing_directory_archive(directory=17 * 1024 * 1024):
    import struct
    # Explicit synthetic TIFF: packed complex-int16, directory after >16 MiB.
    rows, samples = 4, 3
    pixels = bytes(range(rows * samples * 4))
    fields = [
        (256, 4, 1, samples), (257, 4, 1, rows), (258, 3, 1, 32),
        (259, 3, 1, 1), (262, 3, 1, 1), (273, 4, rows, 0),
        (277, 3, 1, 1), (278, 4, 1, 1), (279, 4, rows, 0),
        (339, 3, 1, 5),
    ]
    table_end = directory + 2 + len(fields) * 12 + 4
    fields[5] = (273, 4, rows, table_end)
    fields[8] = (279, 4, rows, table_end + rows * 4)
    table = struct.pack('<H', len(fields))
    for tag, kind, count, value in fields:
        table += struct.pack('<HHII', tag, kind, count, value)
    table += struct.pack('<I', 0)
    table += struct.pack('<4I', *(16 + row * samples * 4 for row in range(rows)))
    table += struct.pack('<4I', *([samples * 4] * rows))
    payload = b'II' + struct.pack('<HI', 42, directory) + bytes(8) + pixels
    payload += bytes(directory - len(payload)) + table
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('measurement.tiff', payload)
    data = archive.getvalue()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = z.getinfo('measurement.tiff')
    class Session(_FakeRangeSession):
        def __init__(self, data):
            super().__init__(data)
            self.measurement_bytes = 0
            self.requests = []
        def get(self, url, headers, **kwargs):
            response = super().get(url, headers, **kwargs)
            if self.current_category == 'measurement':
                self.measurement_bytes += len(response.content)
            self.requests.append(headers['Range'])
            return response
    target = dict(file_name='synthetic.tiff', burst_index=1, lines=1, samples=samples,
                  row_bytes=samples*4, source_byteorder='<', source_sha256='synthetic',
                  source_meta=dict(dtype='complex64', bits_per_sample=32, samples_per_pixel=1,
                                   sample_format=5,
                                   dataoffsets=(0,)), source_stream=io.BytesIO(pixels[12:24]))
    return Session(data), data, info, target


def test_two_pass_stream_compares_pixels_before_trailing_directory():
    session, data, info, target = _trailing_directory_archive()
    checkpoints = []
    progress = {}
    result = stream_and_compare(session, 'https://datapool.asf.alaska.edu/test.zip',
                                len(data), info, [target], 2*info.compress_size,
                                progress, lambda p: checkpoints.append(dict(p)))
    assert result['bursts'][0]['complex_samples_compared'] == 3
    assert result['bursts'][0]['mismatching_complex_samples'] == 0
    assert result['metadata_pass_compressed_bytes'] == info.compress_size
    assert session.measurement_bytes <= 2 * info.compress_size
    assert progress['first_tiff_directory_byte'] > 16 * 1024 * 1024
    assert checkpoints[0]['phase'] == 'samples'


def test_two_pass_stream_reports_sample_mismatch():
    session, data, info, target = _trailing_directory_archive()
    target['source_stream'] = io.BytesIO(bytes(12))
    result = stream_and_compare(session, 'https://datapool.asf.alaska.edu/test.zip',
                                len(data), info, [target], 2*info.compress_size, {})
    assert result['bursts'][0]['mismatching_complex_samples'] == 3


def test_metadata_pass_rejects_bad_crc():
    session, data, info, _ = _trailing_directory_archive()
    info.CRC ^= 1
    start = member_data_offset(session, 'https://datapool.asf.alaska.edu/test.zip', len(data), info)
    try:
        discover_tiff_metadata(session, 'https://datapool.asf.alaska.edu/test.zip',
                               len(data), info, start, {}, None)
    except CompareError as exc:
        assert 'CRC' in str(exc)
    else:
        raise AssertionError('Bad ZIP CRC was accepted')


def test_metadata_window_refuses_missing_bytes():
    window = MetadataWindow(b'II' + bytes(14), 1000, b'metadata', 1008)
    window.seek(500)
    try:
        window.read(4)
    except CompareError:
        pass
    else:
        raise AssertionError('Missing bytes must not be fabricated')


def test_session_refuses_measurement_budget_overrun(monkeypatch):
    import asf_search
    import requests
    monkeypatch.setattr(asf_search.ASFSession, 'auth_with_token', lambda self, token: self)
    session = make_session('synthetic-test-token', 15)
    def response(*args, **kwargs):
        result = requests.Response()
        result.status_code = 206
        result.url = 'https://dy4owt9f80bz7.cloudfront.net/file.zip'
        result.headers = {'Content-Range': 'bytes 0-15/100', 'Content-Length': '16'}
        result._content = bytes(16)
        result._content_consumed = True
        return result
    monkeypatch.setattr(asf_search.ASFSession, 'get', response)
    session.current_category = 'measurement'
    try:
        session.get('https://datapool.asf.alaska.edu/file.zip', headers={'Range': 'bytes=0-15'})
    except CompareError as exc:
        assert 'cap' in str(exc)
    else:
        raise AssertionError('Transfer budget was exceeded')


def test_session_refuses_total_transfer_budget_overrun(monkeypatch):
    from scripts import compare_parent_slc_bursts as comparator
    monkeypatch.setattr(comparator, 'MAX_TOTAL_TRANSFER_BYTES', 10)
    test_session_refuses_measurement_budget_overrun(monkeypatch)


def test_metadata_window_reads_across_contiguous_header_and_directory():
    window = MetadataWindow(bytes(range(16)), 16, bytes(range(16, 32)), 32)
    window.seek(8)
    assert window.read(20) == bytes(range(8, 28))


def test_two_pass_rejects_parent_annotation_shape_disagreement():
    session, data, info, target = _trailing_directory_archive()
    target['expected_parent_shape'] = (5, 3)
    try:
        stream_and_compare(session, 'https://datapool.asf.alaska.edu/test.zip',
                           len(data), info, [target], 2*info.compress_size, {})
    except CompareError as exc:
        assert 'annotation' in str(exc)
    else:
        raise AssertionError('Parent annotation disagreement was accepted')


def test_complex_samples_survive_every_small_block_alignment():
    payload = bytes(range(32))
    for parent_start in range(100, 104):
        for chunk_size in range(1, 10):
            target = dict(parent_start=parent_start, parent_end=parent_start+32,
                          source_start=0, row_bytes=16, samples=4, file_name='synthetic',
                          mismatching_complex_samples=0, compared_bytes=0, first_mismatch=None)
            source = io.BytesIO(payload)
            stream = bytes(parent_start) + payload + bytes(8)
            for offset in range(0, len(stream), chunk_size):
                compare_intersection(stream[offset:offset+chunk_size], offset, target, source)
            assert target['compared_bytes'] == 32
            assert target['mismatching_complex_samples'] == 0
            assert target['pending_sample_bytes'] == b''


def test_mismatch_in_split_sample_is_counted_once_and_located():
    payload = bytes(range(16))
    altered = bytearray(payload)
    altered[6] ^= 0x40
    target = dict(parent_start=103, parent_end=119, source_start=0, row_bytes=8,
                  samples=2, file_name='synthetic', mismatching_complex_samples=0,
                  compared_bytes=0, first_mismatch=None)
    source = io.BytesIO(payload)
    for offset in range(0, 16, 3):
        compare_intersection(bytes(altered[offset:offset+3]), 103+offset, target, source)
    assert target['compared_bytes'] == 16
    assert target['mismatching_complex_samples'] == 1
    assert target['first_mismatch'] == dict(burst_row=0, sample_in_row=1, component_bytes_differ=2)


def test_split_sample_rejects_gap_between_blocks():
    target = dict(parent_start=0, parent_end=8, source_start=0, row_bytes=8,
                  samples=2, file_name='synthetic', mismatching_complex_samples=0,
                  compared_bytes=0, first_mismatch=None)
    source = io.BytesIO(bytes(8))
    compare_intersection(bytes(2), 0, target, source)
    try:
        compare_intersection(bytes(4), 3, target, source)
    except CompareError as exc:
        assert 'gap' in str(exc)
    else:
        raise AssertionError('A skipped byte was accepted')


def test_two_pass_handles_unaligned_decompression_and_range_boundaries(monkeypatch):
    from scripts import compare_parent_slc_bursts as comparator
    monkeypatch.setattr(comparator, 'OUTPUT_BLOCK_BYTES', 257)
    monkeypatch.setattr(comparator, 'MAX_RANGE_BYTES', 101)
    session, data, info, target = _trailing_directory_archive(4096)
    result = stream_and_compare(session, 'https://datapool.asf.alaska.edu/test.zip',
                               len(data), info, [target], 2*info.compress_size, {})
    assert result['bursts'][0]['mismatching_complex_samples'] == 0
    assert result['bursts'][0]['complex_samples_compared'] == 3


def test_range_retries_connection_and_timeout_without_advancing(monkeypatch):
    from scripts import compare_parent_slc_bursts as comparator
    from requests.exceptions import ConnectionError, Timeout
    monkeypatch.setattr(comparator.time, 'sleep', lambda seconds: None)
    class Session:
        current_category = 'metadata'
        def __init__(self): self.requests = []
        def get(self, url, headers, **kwargs):
            self.requests.append(headers['Range'])
            if len(self.requests) == 1: raise ConnectionError('synthetic')
            if len(self.requests) == 2: raise Timeout('synthetic')
            return _FakeResponse(bytes(range(16)), headers['Range'])
    session = Session()
    assert fetch_range(session, 'https://datapool.asf.alaska.edu/test.zip', 4, 7, 16, 'measurement') == bytes(range(4, 8))
    assert session.requests == ['bytes=4-7'] * 3
    assert session.current_category == 'metadata'


def test_range_retries_interrupted_body_and_closes_response(monkeypatch):
    from scripts import compare_parent_slc_bursts as comparator
    from requests.exceptions import ChunkedEncodingError
    monkeypatch.setattr(comparator.time, 'sleep', lambda seconds: None)
    class Broken:
        headers = {'Content-Range': 'bytes 0-3/8'}
        closed = False
        @property
        def content(self): raise ChunkedEncodingError('synthetic')
        def close(self): self.closed = True
    broken = Broken()
    class Session:
        current_category = 'metadata'
        calls = 0
        def get(self, url, headers, **kwargs):
            self.calls += 1
            return broken if self.calls == 1 else _FakeResponse(bytes(8), headers['Range'])
    session = Session()
    assert fetch_range(session, 'https://datapool.asf.alaska.edu/test.zip', 0, 3, 8, 'measurement') == bytes(4)
    assert session.calls == 2 and broken.closed


def test_range_stops_after_three_failures_without_leaking_error(monkeypatch):
    from scripts import compare_parent_slc_bursts as comparator
    from requests.exceptions import ConnectionError
    monkeypatch.setattr(comparator.time, 'sleep', lambda seconds: None)
    class Session:
        current_category = 'metadata'
        calls = 0
        def get(self, *args, **kwargs):
            self.calls += 1
            raise ConnectionError('synthetic-sensitive-url')
    session = Session()
    try:
        fetch_range(session, 'https://datapool.asf.alaska.edu/test.zip', 0, 3, 8, 'measurement')
    except CompareError as exc:
        assert '3 attempts' in str(exc)
        assert 'sensitive' not in str(exc)
    else: raise AssertionError('Repeated connection failures did not stop')
    assert session.calls == 3 and session.current_category == 'metadata'


def test_connection_failures_reserve_transfer_budget(monkeypatch):
    import asf_search
    from requests.exceptions import ConnectionError
    monkeypatch.setattr(asf_search.ASFSession, 'auth_with_token', lambda self, token: self)
    def fail(*args, **kwargs): raise ConnectionError('synthetic')
    monkeypatch.setattr(asf_search.ASFSession, 'get', fail)
    session = make_session('synthetic-test-token', 32)
    session.current_category = 'measurement'
    for _ in range(2):
        try: session.get('https://datapool.asf.alaska.edu/test.zip', headers={'Range': 'bytes=0-15'})
        except ConnectionError: pass
    assert session.transfer_budget_bytes == 32
    try: session.get('https://datapool.asf.alaska.edu/test.zip', headers={'Range': 'bytes=0-15'})
    except CompareError as exc: assert 'cap' in str(exc)
    else: raise AssertionError('Failed transfers bypassed the budget')


def test_range_validation_failure_is_not_retried():
    class Session:
        current_category = 'metadata'
        calls = 0
        def get(self, url, headers, **kwargs):
            self.calls += 1
            return _FakeResponse(bytes(8), 'bytes=1-4')
    session = Session()
    try: fetch_range(session, 'https://datapool.asf.alaska.edu/test.zip', 0, 3, 8, 'measurement')
    except CompareError: pass
    else: raise AssertionError('Invalid range was accepted')
    assert session.calls == 1


def _summary_fixture():
    source = dict(provider_pixel_payload_bytes=12, parent_granule_id='parent',
                  burst_index=1, source_sha256='synthetic')
    result = dict(file_name='burst', complex_samples_compared=3, parent_row_count=1,
                  parent_burst_index=1, source_sha256='synthetic', mismatching_complex_samples=0)
    product = dict(parent_granule_id='parent', parent_tiff_shape=[4,3], bursts=[result])
    return [product], {'burst':source}


def test_final_summary_uses_reviewed_payload_without_lines_field():
    products, sources = _summary_fixture()
    assert summarize_completed_products(products, sources) == dict(
        complex_samples_compared=3, expected_complex_samples=3, mismatching_complex_samples=0)


def test_final_summary_rejects_incomplete_duplicate_counts_and_identity():
    import copy
    products, sources = _summary_fixture()
    variants = [[], copy.deepcopy(products), copy.deepcopy(products), copy.deepcopy(products)]
    variants[1][0]['bursts'] *= 2
    variants[2][0]['bursts'][0]['complex_samples_compared'] = 2
    variants[3][0]['bursts'][0]['source_sha256'] = 'changed'
    for variant in variants:
        try: summarize_completed_products(variant, sources)
        except CompareError: pass
        else: raise AssertionError('Incomplete or inconsistent result was accepted')


def test_final_summary_preserves_mismatch_count():
    products, sources = _summary_fixture()
    products[0]['bursts'][0]['mismatching_complex_samples'] = 1
    assert summarize_completed_products(products, sources)['mismatching_complex_samples'] == 1
