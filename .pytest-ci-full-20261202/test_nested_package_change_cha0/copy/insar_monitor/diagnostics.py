"""Operator-invoked live diagnostics. Failure is data, never fabricated scenes."""
from __future__ import annotations
import importlib.metadata
import json
import os
import platform
import shutil
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path

from .catalogue import AsfCatalogue
from .config import Settings
from .download_config import DownloadSettings
from .ingestion import download_burst
from .models import SearchRequest
from .provenance import atomic_json, verify_run
from .replay import replay_run
from .subset import prepare_subset
from .transfer import Credentials


def doctor() -> dict:
    hosts = {}
    for host in ('api.daac.asf.alaska.edu', 'sentinel1-burst.asf.alaska.edu', 'urs.earthdata.nasa.gov'):
        try:
            socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            hosts[host] = {'status': 'DNS_RESOLVED'}
        except OSError as exc:
            hosts[host] = {'status': 'DNS_FAILED', 'error_type': type(exc).__name__, 'errno': exc.errno}
    try:
        auth = Credentials.from_environment().mode
    except RuntimeError:
        auth = 'LOCAL_CREDENTIAL_CONFIG_INVALID'
    burst2safe = shutil.which('burst2safe')
    if os.environ.get('EARTHDATA_TOKEN'):
        burst_auth = 'TOKEN_CONFIGURED_NOT_VALIDATED'
    elif auth == 'LOCAL_CREDENTIAL_CONFIG_INVALID':
        burst_auth = auth
    elif auth == 'TOKEN':
        burst_auth = 'TOKEN_CONFIGURED_NOT_VALIDATED'
    elif auth == 'USERNAME_PASSWORD':
        burst_auth = 'LOCAL_NETRC_CONFIGURED_NOT_VALIDATED'
    elif os.environ.get('EARTHDATA_USERNAME') and os.environ.get('EARTHDATA_PASSWORD'):
        burst_auth = 'USERNAME_PASSWORD_CONFIGURED_NOT_VALIDATED'
    else:
        burst_auth = auth
    versions = {}
    for name in ('httpx', 'pydantic', 'numpy', 'tifffile', 'defusedxml'):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return {'kind': 'LOCAL_NETWORK_AND_DEPENDENCY_DIAGNOSTICS',
            'checked_at': datetime.now(timezone.utc).isoformat(), 'python': sys.version.split()[0],
            'platform': platform.platform(), 'dns': hosts, 'credential_mode': auth,
            'multi_burst_acquisition': {
                'executable': burst2safe,
                'executable_status': 'FOUND' if burst2safe else 'MISSING',
                'credential_status': burst_auth,
                'download_performed': False,
            },
            'versions': versions, 'download_performed': False,
            'note': 'DNS success is not HTTP success; credential presence is not authentication.'}


def live_check(request_file: Path, output: Path, settings: Settings, *, get_one_burst=False,
               download_settings: DownloadSettings | None = None):
    """One real small catalogue -> subset -> replay check, optionally one SAFE.

    A new evidence directory is required. No fixture loading or fallback path exists.
    Partial evidence remains when a stage fails. Returns a report; CLI uses nonzero
    exit status for BLOCKED or FAILED, not a successful empty result.
    """
    output.mkdir(parents=True, exist_ok=False)
    report = {'kind': 'LIVE_PIPELINE_VALIDATION', 'status': 'RUNNING',
              'started_at': datetime.now(timezone.utc).isoformat(), 'stages': [],
              'download_requested': get_one_burst, 'download_performed': False}
    atomic_json(output / 'doctor.json', doctor())
    try:
        query = SearchRequest.model_validate_json(request_file.read_text(encoding='utf-8'))
        settings = settings.model_copy(update={'data_dir': output / 'catalogue_runs'})
        provider = AsfCatalogue(settings=settings)
        report['active_stage'] = 'SLC_SEARCH'
        discovery = provider.search(query)
        atomic_json(output / 'slc.json', discovery.model_dump(mode='json'))
        if not discovery.catalogue_complete or not discovery.metadata_valid or not discovery.products:
            raise ValueError('Live SLC catalogue empty, incomplete or invalid')
        report['stages'].append({'stage': 'SLC_SEARCH', 'products': len(discovery.products),
                                 'selected_stacks': discovery.selected_stacks})
        report['active_stage'] = 'BURST_PREPARATION'
        subset = prepare_subset(discovery, provider)
        atomic_json(output / 'subset.json', subset)
        if subset['subset_status'] != 'PREPARED_METADATA_ONLY':
            raise ValueError('Live burst subset preparation blocked')
        report['stages'].append({'stage': 'BURST_PREPARATION', 'burst_products': len(subset['burst_products'])})
        report['active_stage'] = 'REPLAY'
        replayed = []
        for run in sorted(settings.data_dir.iterdir()):
            if not run.is_dir():
                continue
            verify_run(run)
            replayed.append(replay_run(run))
        atomic_json(output / 'replays.json', replayed)
        report['stages'].append({'stage': 'REPLAY', 'count': len(replayed)})
        if get_one_burst:
            report['active_stage'] = 'DOWNLOAD_ONE_BURST'
            result = download_burst(subset, 0, 0, 0, output / 'downloads', download_settings)
            report['download_performed'] = True
            report['stages'].append({'stage': 'DOWNLOAD_ONE_BURST', 'result_status': result['status'],
                                     'granule_id': result['granule_id'],
                                     'asset_response_body_bytes': result['current_asset_response_body_bytes']})
        report.update(status='PASSED', finished_at=datetime.now(timezone.utc).isoformat())
        report.pop('active_stage', None)
    except Exception as exc:
        report.update(status='FAILED', error_type=type(exc).__name__, finished_at=datetime.now(timezone.utc).isoformat())
        # For transport failures capture class/errno, never URLs/token-bearing exceptions.
        causes = []
        while exc is not None and len(causes) < 6:
            causes.append({'type': type(exc).__name__, 'errno': getattr(exc, 'errno', None)})
            exc = exc.__cause__
        report['error_chain'] = causes
    atomic_json(output / 'validation.json', report)
    return report
