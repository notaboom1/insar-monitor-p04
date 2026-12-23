"""One explicitly selected ASF burst, not an implicit full-stack download."""
from __future__ import annotations
import json
import importlib.metadata
import platform
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .download_config import DownloadSettings
from .burst_assets import BurstAssetDownloader, burst_asset_sources as burst_asset_sources
from .models import Scene
from .planning import canonical_hash
from .provenance import atomic_json, code_hash
from .safe_validation import extract_and_validate, require_io_dependencies, validate_safe
from .transfer import (BurstDownloader, Credentials, DownloadError, IntegrityError, AuthenticationRequired,
                       check_disk, file_lock, file_sha256, validate_source)


def select_burst(plan: dict, stack_index: int, epoch_index: int, burst_index: int) -> tuple[Scene, str]:
    digest = plan.get('manifest_hash')
    if not digest or canonical_hash({k: v for k, v in plan.items() if k != 'manifest_hash'}) != digest:
        raise ValueError('Plan integrity check failed')
    if (plan.get('schema_version') == '0.2' and plan.get('kind') == 'single_burst_selection'
            and plan.get('provider') == 'ASF'):
        products = plan.get('burst_products')
        if ((stack_index, epoch_index, burst_index) != (0, 0, 0)
                or any(type(i) is not int for i in (stack_index, epoch_index, burst_index))
                or not isinstance(products, list) or len(products) != 1):
            raise ValueError('Exactly one standalone burst is required')
        chosen = Scene.model_validate(products[0])
        if chosen.product_type != 'BURST' or not chosen.parent_slc_id or chosen.burst_index is None:
            raise ValueError('Invalid standalone burst metadata')
        return validate_burst_identity(chosen)
    if (plan.get('schema_version') != '0.2' or plan.get('kind') != 'acquisition_plan_not_deformation'
            or plan.get('provider') != 'ASF' or plan.get('subset_status') != 'PREPARED_METADATA_ONLY'
            or plan.get('preparation_errors') or plan.get('full_slc_fallback_allowed') is not False):
        raise ValueError('A prepared M0.1+ subset plan without errors/fallback is required')
    if any(type(i) is not int or i < 0 for i in (stack_index, epoch_index, burst_index)):
        raise ValueError('Stack, epoch and burst indices must be non-negative integers')
    try:
        stack = plan['stacks'][stack_index]
        epoch = stack['epochs'][epoch_index]
        gid = epoch['granule_ids'][burst_index]
    except (KeyError, IndexError, TypeError):
        raise ValueError('Selected stack/epoch/burst does not exist') from None
    if not epoch.get('complete_burst_set') or epoch.get('missing_full_burst_ids'):
        raise ValueError('Incomplete epoch is blocked')
    if len(epoch['granule_ids']) != len(set(epoch['granule_ids'])):
        raise ValueError('Duplicate burst IDs in selected epoch')
    scenes = [Scene.model_validate(p) for p in plan.get('burst_products', []) if p.get('granule_id') in epoch['granule_ids']]
    if len(scenes) != len(epoch['granule_ids']) or len({s.granule_id for s in scenes}) != len(scenes):
        raise ValueError('Selected epoch has missing or duplicate burst metadata')
    if {s.full_burst_id for s in scenes} != set(stack['required_full_burst_ids']):
        raise ValueError('Selected epoch does not match required burst layout')
    for s in scenes:
        if (s.product_type != 'BURST' or s.stack_key != stack['stack_key'] or s.subswath != stack['subswath']
                or s.acquisition_id != epoch['acquisition_id'] or s.burst_index is None or not s.parent_slc_id):
            raise ValueError('Burst identity does not match selected epoch/stack')
    chosen = next(s for s in scenes if s.granule_id == gid)
    return validate_burst_identity(chosen)


def validate_burst_identity(chosen: Scene) -> tuple[Scene, str]:
    gid = chosen.granule_id
    parsed = urlsplit(chosen.url or '')
    if (parsed.scheme != 'https' or parsed.netloc != 'sentinel1-burst.asf.alaska.edu' or parsed.query or parsed.fragment
            or parsed.path != f'/{chosen.parent_slc_id}/{chosen.subswath}/{chosen.polarization}/{chosen.burst_index}.tiff'):
        raise ValueError('Catalogue TIFF URL disagrees with burst parent/index/swath/polarization')
    import re
    parent = re.fullmatch(r'(S1[ABCD])_IW_SLC__1S(?:SV|SH|DV|DH)_(\d{8}T\d{6})_(\d{8}T\d{6})_(\d{6})_([A-Fa-f0-9]{6})_([A-Fa-f0-9]{4})', chosen.parent_slc_id)
    granule = re.fullmatch(r'S1_(\d+)_(IW[123])_(\d{8}T\d{6})_(VV|VH|HH|HV)_([A-Fa-f0-9]{4})-BURST', gid)
    if (not parent or not granule or parent[1] != 'S1' + chosen.platform[-1] or int(parent[4]) != chosen.absolute_orbit
            or parent[6].upper() != granule[5].upper() or granule[2] != chosen.subswath
            or granule[4] != chosen.polarization
            or not chosen.full_burst_id
            or not re.fullmatch(r'\d{3}_\d+_IW[123]', chosen.full_burst_id)
            or not 1 <= int(chosen.full_burst_id.split('_')[0]) <= 175
            or chosen.full_burst_id.split('_')[1:] != [granule[1], chosen.subswath]):
        raise ValueError('Catalogue burst ID/parent identity mismatch')
    # Documented file_type=zip at the same ASF endpoint, not an invented crop API.
    url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path.removesuffix('.tiff') + '.zip', '', ''))
    validate_source(url)
    return chosen, url


def fetch_burst_assets(scene: Scene, downloader: BurstAssetDownloader, *, offline: bool = False) -> dict:
    """Fetch the exact local2safe TIFF/XML inputs through a shared bounded downloader."""
    tiff = downloader.fetch_asset(scene, 'tiff', offline=offline)
    xml = downloader.fetch_asset(scene, 'xml', offline=offline)
    return {'granule_id': scene.granule_id, 'parent_slc_id': scene.parent_slc_id,
            'burst_index': scene.burst_index, 'tiff': tiff, 'xml': xml}


def _existing_parent(path):
    path = path.resolve()
    while not path.exists():
        path = path.parent
    return path


def preflight_burst(plan: dict, stack: int, epoch: int, burst: int, output: Path,
                    settings: DownloadSettings) -> dict:
    scene, url = select_burst(plan, stack, epoch, burst)
    cache = _existing_parent(settings.cache_dir)
    dest = _existing_parent(output)
    same_device = os.stat(cache).st_dev == os.stat(dest).st_dev
    # Upper allocation bounds, not size predictions. Deliberately conservative for cache hits.
    if same_device:
        budgets = [check_disk(cache, settings.max_archive_bytes + settings.max_unpacked_bytes, settings.reserve_free_bytes)]
    else:
        budgets = [check_disk(cache, settings.max_archive_bytes, settings.reserve_free_bytes),
                   check_disk(dest, settings.max_unpacked_bytes, settings.reserve_free_bytes)]
    return {'status': 'DISK_PREFLIGHT_PASSED', 'selection': {'stack': stack, 'epoch': epoch, 'burst': burst},
            'granule_id': scene.granule_id, 'source_url': url, 'plan_hash': plan['manifest_hash'],
            'catalogued_sample_bytes_hint': scene.size_bytes, 'same_filesystem': same_device,
            'disk_checks': budgets, 'limits': settings.model_dump(mode='json'),
            'network_access_checked': False, 'auth_checked': False,
            'scope': 'ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK',
            'note': 'Archive/unpacked limits are hard allocation bounds, not an estimate of actual bytes.'}


def download_burst(plan: dict, stack: int, epoch: int, burst: int, output: Path,
                   settings: DownloadSettings | None = None, *, downloader: BurstDownloader | None = None):
    settings = settings or DownloadSettings()
    scene, url = select_burst(plan, stack, epoch, burst)
    require_io_dependencies()  # Fail before spending bytes if validators are unavailable.
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    ident = f'{plan["manifest_hash"][:16]}-s{stack}-e{epoch}-b{burst}'
    target = output / ident
    with file_lock(output / (ident + '.lock')):
        if target.exists():
            receipt_path = target / 'result.json'
            if not receipt_path.is_file():
                raise IntegrityError('Existing output has no completion receipt; use a fresh output root')
            receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            if (receipt.get('receipt_hash') != canonical_hash({k: v for k, v in receipt.items() if k != 'receipt_hash'})
                    or receipt.get('plan_hash') != plan['manifest_hash'] or receipt.get('granule_id') != scene.granule_id
                    or receipt.get('source_url') != url):
                raise IntegrityError('Existing download receipt integrity/identity failed')
            safes = list(target.glob('*.SAFE'))
            if len(safes) != 1:
                raise IntegrityError('Existing output SAFE root is missing/ambiguous')
            checked = validate_safe(safes[0], scene, settings=settings)
            if checked['files'] != receipt['validation']['files']:
                raise IntegrityError('Existing SAFE has changed since validation')
            reused = {**receipt, 'reused_completed_output': True, 'current_asset_response_body_bytes': 0}
            reused.pop('receipt_hash')
            reused['receipt_hash'] = canonical_hash(reused)
            return reused
        preflight = preflight_burst(plan, stack, epoch, burst, output, settings)
        run_id = uuid.uuid4().hex
        evidence = output / 'runs' / run_id
        evidence.mkdir(parents=True, exist_ok=False)
        report = {'schema_version': '0.3', 'status': 'RUNNING', 'run_id': run_id,
                  'started_at': datetime.now(timezone.utc).isoformat(), 'code_sha256': code_hash(),
                  'python': platform.python_version(),
                  'versions': {name: importlib.metadata.version(name) for name in ('httpx', 'tifffile', 'defusedxml', 'pydantic')},
                  'plan_hash': plan['manifest_hash'], 'granule_id': scene.granule_id, 'source_url': url,
                  'scope': 'ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK', 'preflight': preflight}
        atomic_json(evidence / 'selected_scene.json', scene.model_dump(mode='json'))
        atomic_json(evidence / 'result.json', report)
        owned = downloader is None
        try:
            downloader = downloader or BurstDownloader(settings)
            archive = downloader.fetch(url, scene.granule_id + '.zip')
            # Recheck bytes before handing the archive to the extractor.
            if file_sha256(Path(archive['path'])) != archive['sha256']:
                raise IntegrityError('Archive changed after transport verification')
            report['archive'] = archive
            atomic_json(evidence / 'result.json', report)
            validation = extract_and_validate(Path(archive['path']), target, scene, settings)
            report.update(status='DOWNLOADED_AND_STRUCTURALLY_VALIDATED',
                          finished_at=datetime.now(timezone.utc).isoformat(), validation=validation,
                          scientific_readiness='NOT_VALIDATED',
                          actual_retained_data_bytes=archive['bytes'] + validation['safe_bytes'],
                          transfer_measurement_scope='ASSET_RESPONSE_BODY_BYTES_EXCLUDING_HEADERS_TLS_POLLING_AUTH',
                          current_asset_response_body_bytes=archive['asset_response_body_bytes'])
            report['receipt_hash'] = canonical_hash(report)
            atomic_json(target / 'result.json', report)
            atomic_json(evidence / 'result.json', report)
            return report
        except Exception as exc:
            # Avoid serializing arbitrary exception text containing credentials/signed URLs.
            if isinstance(exc, AuthenticationRequired):
                report['authentication_failure'] = exc.safe_details()
            report.update(status='FAILED', error_type=type(exc).__name__,
                          failed_at=datetime.now(timezone.utc).isoformat(),
                          last_asset_response_body_bytes=getattr(downloader, 'body_bytes', 0),
                          last_transfer_request_count=getattr(downloader, 'request_count', 0))
            atomic_json(evidence / 'result.json', report)
            raise
        finally:
            if owned and downloader is not None:
                downloader.close()
