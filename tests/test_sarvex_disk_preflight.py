import hashlib
import json
from types import SimpleNamespace

import pytest

from insar_monitor.asf_cart import SafeArchiveSettings, safe_additional_bytes, safe_url
from insar_monitor.transfer import DownloadError, check_disk

PARENT = 'S1A_IW_SLC__1SDV_20251225T162943_20251225T163010_062474_07D3D6_E8A2'


def test_disk_error_reports_free_and_required(tmp_path, monkeypatch):
    monkeypatch.setattr('insar_monitor.transfer.shutil.disk_usage',
                        lambda _: SimpleNamespace(free=2 * 1024**3))
    with pytest.raises(DownloadError, match=r'вільно 2.00 GiB, потрібно 5.00 GiB'):
        check_disk(tmp_path, 4 * 1024**3, 1024**3)


def test_completed_safe_cache_does_not_reserve_second_archive(tmp_path):
    settings = SafeArchiveSettings(cache_dir=tmp_path / 'cache')
    url, filename = safe_url(PARENT), PARENT + '.zip'
    key = hashlib.sha256((url + '\0' + filename).encode()).hexdigest()
    root = settings.cache_dir / key
    root.mkdir(parents=True)
    (root / 'asset.zip').write_bytes(b'archive')
    receipt = {'source_url': url, 'filename': filename,
               'status': 'ARCHIVE_COMPLETE_UNVALIDATED', 'bytes': 7,
               'sha256': hashlib.sha256(b'archive').hexdigest()}
    (root / 'receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
    assert safe_additional_bytes(settings, PARENT, 7, tmp_path) == 0
    receipt['bytes'] = 8
    (root / 'receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
    assert safe_additional_bytes(settings, PARENT, 7, tmp_path) > 0
