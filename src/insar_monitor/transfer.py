"""Bounded, resumable ASF burst ZIP transport.

Only canonical public ASF extraction URLs are persisted. Signed redirects and
credentials stay in memory. A strong ETag is required for safe byte-range resume.
No range support, or a changed validator, means restart, never blind append.
"""
from __future__ import annotations
import hashlib
import json
import logging
import netrc
import os
import re
import shutil
import time
import threading
from datetime import datetime, timedelta
from contextlib import contextmanager
from dataclasses import dataclass, field
from email.message import Message
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit, urljoin

import httpx
from .download_config import DownloadSettings
from .provenance import atomic_json

EXTRACTOR = 'sentinel1-burst.asf.alaska.edu'
URS = 'urs.earthdata.nasa.gov'
# ASF datapool redirects to this distribution, observed in the parent-SLC transfer.
ASF_CLOUDFRONT_HOST = 'dy4owt9f80bz7.cloudfront.net'
# Current ASF username/password flow: first establish an Earthdata access token,
# then use the same Basic-authenticated OAuth request to create the ASF cookie.
AUTH_CLIENT_ID = 'BO_n7nTIlMljdvU6kRRB3g'
AUTH_TOKEN_URL = f'https://{URS}/api/users/find_or_create_token'
AUTH_URL = (f'https://{URS}/oauth/authorize?splash=false&client_id={AUTH_CLIENT_ID}'
            '&response_type=code&redirect_uri=https://auth.asf.alaska.edu/login')
# Same authentication bootstrap used by the upstream burst2safe downloader.
COOKIE_URL = ('https://sentinel1.asf.alaska.edu/METADATA_RAW/SA/'
              'S1A_IW_RAW__0SSV_20141229T072718_20141229T072750_003931_004B96_B79F.iso.xml')
SOURCE_RE = re.compile(r'/S1[ABCD]_IW_SLC__1S(?:SV|SH|DV|DH)_\d{8}T\d{6}_\d{8}T\d{6}_\d{6}_[A-Fa-f0-9]{6}_[A-Fa-f0-9]{4}/IW[123]/(?:VV|VH|HH|HV)/\d{1,4}\.zip')
logger = logging.getLogger('insar_monitor.download')

_BURST_ZIP_NAME = re.compile(
    r'^S1_(?P<burst>\d+)_(?P<swath>IW[123])_(?P<time>\d{8}T\d{6})_'
    r'(?P<polarization>VV|VH|HH|HV)_[A-Fa-f0-9]{4}-BURST\.zip$'
)
_ASF_SAFE_ZIP_NAME = re.compile(
    r'^S1[ABCD]_IW_SLC__1S(?P<polarization>SV|SH)_(?P<start>\d{8}T\d{6})_'
    r'(?P<stop>\d{8}T\d{6})_\d{6}_[A-Fa-f0-9]{6}_[A-Fa-f0-9]{4}\.zip$'
)


class DownloadError(RuntimeError):
    """Messages are deliberately safe to include in receipts and logs."""


class AuthenticationRequired(DownloadError):
    def __init__(self, message, *, reason_code='EARTHDATA_AUTH_REQUIRED', http_status=None,
                 auth_host=None, auth_stage=None):
        super().__init__(message)
        self.reason_code = reason_code
        self.http_status = http_status
        self.auth_host = auth_host
        self.auth_stage = auth_stage

    def safe_details(self):
        allowed = {'EARTHDATA_AUTH_REQUIRED', 'TOKEN_BOOTSTRAP_REQUIRES_LOGIN',
                   'EARTHDATA_INVALID_CREDENTIALS', 'EARTHDATA_PROFILE_INCOMPLETE',
                   'BOOTSTRAP_HTTP_ERROR', 'BOOTSTRAP_BODY_LIMIT',
                   'BOOTSTRAP_RESPONSE_INVALID', 'BOOTSTRAP_TOKEN_MISSING',
                   'ASF_SESSION_COOKIE_MISSING', 'ASF_ACCESS_DENIED'}
        details = {'reason_code': self.reason_code if self.reason_code in allowed else 'AUTHENTICATION_FAILED',
                'http_status': self.http_status if type(self.http_status) is int and 100 <= self.http_status <= 599 else None}
        if self.auth_host in {URS, 'sentinel1.asf.alaska.edu', 'cumulus.asf.alaska.edu', 'auth.asf.alaska.edu', 'datapool.asf.alaska.edu'}:
            details['auth_host'] = self.auth_host
        if self.auth_stage in {'EARTHDATA_TOKEN', 'ASF_OAUTH_COOKIE', 'ASF_BURST'}:
            details['auth_stage'] = self.auth_stage
        return details


class IntegrityError(DownloadError):
    pass


class ResponseBodyBudget:
    """Shared consumed raw-body budget, including failed attempts and auth.

    This counts bytes delivered by HTTPX, not headers/TLS or unread socket data.
    A crossing chunk is counted before refusal; network prefetch is not bounded
    by this application-level accounting. No request URLs or headers are stored.
    """
    def __init__(self, maximum: int):
        if type(maximum) is not int or maximum <= 0:
            raise ValueError("Response body budget must be a positive integer")
        self.maximum = maximum
        self.consumed = 0
        self.responses = 0
        self._lock = threading.Lock()

    def charge(self, size: int):
        if type(size) is not int or size < 0:
            raise ValueError("Response byte count must be a nonnegative integer")
        with self._lock:
            self.consumed += size
            if self.consumed > self.maximum:
                raise DownloadError("Shared HTTP response byte budget exceeded")

    def require_available(self):
        with self._lock:
            if self.consumed >= self.maximum:
                raise DownloadError("Shared HTTP response byte budget exhausted before request")

    def receipt(self):
        with self._lock:
            return {"scope": "CONSUMED_RAW_HTTP_RESPONSE_BODY_BYTES",
                    "maximum_bytes": self.maximum, "consumed_bytes": self.consumed,
                    "responses_observed": self.responses,
                    "exceeded": self.consumed > self.maximum}

    def observe(self, response: httpx.Response):
        marker = "insar_response_budget_" + str(id(self))
        if response.extensions.get(marker):
            return
        response.extensions[marker] = True
        with self._lock:
            self.responses += 1
        if response.is_stream_consumed:
            self.charge(len(response.content))
            return
        budget = self
        original = response.stream
        if not isinstance(original, httpx.SyncByteStream):
            raise DownloadError("Response budget requires a synchronous HTTP stream")
        class CountedStream(httpx.SyncByteStream):
            def __iter__(self):
                for block in original:
                    try:
                        budget.charge(len(block))
                    except DownloadError:
                        original.close()
                        raise
                    yield block
            def close(self):
                original.close()
        response.stream = CountedStream()


def _classify_earthdata_error(response) -> str:
    """Return one safe provider reason without retaining the response body."""
    if response.status_code != 401:
        return 'BOOTSTRAP_HTTP_ERROR'
    body = bytearray()
    try:
        for block in response.iter_raw():
            body.extend(block)
            if len(body) > 16 * 1024:
                return 'BOOTSTRAP_HTTP_ERROR'
        payload = json.loads(bytes(body).decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 'BOOTSTRAP_HTTP_ERROR'
    if not isinstance(payload, dict):
        return 'BOOTSTRAP_HTTP_ERROR'
    error = payload.get('error')
    description = payload.get('error_description')
    if error == 'invalid_credentials':
        return 'EARTHDATA_INVALID_CREDENTIALS'
    if error in {'profile_incomplete', 'profile_required'}:
        return 'EARTHDATA_PROFILE_INCOMPLETE'
    if isinstance(description, str) and 'profile' in description.lower():
        return 'EARTHDATA_PROFILE_INCOMPLETE'
    return 'BOOTSTRAP_HTTP_ERROR'


@dataclass(repr=False)
class Credentials:
    token: str | None = field(default=None, repr=False)
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)

    @property
    def mode(self):
        return 'TOKEN' if self.token else 'USERNAME_PASSWORD' if self.username and self.password else 'MISSING'

    @classmethod
    def from_environment(cls):
        token = os.environ.get('EARTHDATA_TOKEN')
        if token:
            return cls(token=token)
        username = os.environ.get('EARTHDATA_USERNAME')
        password = os.environ.get('EARTHDATA_PASSWORD')
        if username and password:
            return cls(username=username, password=password)
        f = Path.home() / '.netrc'
        if f.is_file():
            try:
                auth = netrc.netrc(str(f)).authenticators(URS)
            except (OSError, netrc.NetrcParseError):
                raise AuthenticationRequired('Invalid Earthdata .netrc; inspect it locally, do not share secrets') from None
            if auth:
                # netrc(file=...) does not enforce Unix permissions automatically.
                if os.name == 'posix' and f.stat().st_mode & 0o077:
                    raise AuthenticationRequired('Earthdata .netrc must have mode 600')
                return cls(username=auth[0], password=auth[2])
        return cls(username=username, password=password)


def validate_source(url: str) -> None:
    p = urlsplit(url)
    if (p.scheme != 'https' or p.hostname != EXTRACTOR or p.port not in (None, 443)
            or p.username or p.password or p.query or p.fragment or not SOURCE_RE.fullmatch(p.path)):
        raise DownloadError('Only a canonical ASF IW single-burst ZIP endpoint is allowed')
    if int(p.path.rsplit('/', 1)[1].split('.')[0]) > 1499:
        raise DownloadError('Burst index outside documented range')


def _allowed_redirect(url: str) -> None:
    try:
        p = urlsplit(url)
        port = p.port
        h = p.hostname or ''
    except ValueError:
        raise DownloadError('Provider redirected to a malformed HTTPS address') from None
    data_hosts = {EXTRACTOR, 'sentinel1.asf.alaska.edu', 'datapool.asf.alaska.edu', 'cumulus.asf.alaska.edu', 'auth.asf.alaska.edu', URS, ASF_CLOUDFRONT_HOST}
    s3 = bool(re.fullmatch(r'(?:[a-z0-9][a-z0-9.-]*\.)?s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com', h))
    if (p.scheme != 'https' or port not in (None, 443) or p.username is not None or p.password is not None
            or p.fragment or not (h in data_hosts or s3)):
        # Report only a DNS hostname, never a signed URL, path, or query string.
        host = h if re.fullmatch(r'[a-z0-9.-]{1,253}', h) else 'unknown'
        raise DownloadError(f'Provider redirected to a non-allowlisted HTTPS host ({host})')


def file_sha256(path: Path, limit: int | None = None) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as f:
        remaining = limit
        while remaining is None or remaining > 0:
            block = f.read(1024**2 if remaining is None else min(1024**2, remaining))
            if not block:
                break
            digest.update(block)
            if remaining is not None:
                remaining -= len(block)
    if remaining not in (None, 0):
        raise IntegrityError('Partial file shorter than checkpoint')
    return digest.hexdigest()


@contextmanager
def file_lock(path: Path):
    """OS lock automatically released on process exit, including a crash.

    Lock files intentionally remain; file existence is NOT the lock state.
    """
    if path.is_symlink():
        raise IntegrityError('Symlinks are not allowed in cache files')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as f:
        if f.tell() == 0:
            f.write(b'0'); f.flush()
        f.seek(0)
        acquired = False
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            raise DownloadError('Another process is using this cache entry/output') from None
        try:
            yield
        finally:
            if acquired:
                f.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_UN)


def check_disk(path: Path, required: int, reserve: int) -> dict:
    parent = path.resolve()
    while not parent.exists():
        parent = parent.parent
    free = shutil.disk_usage(parent).free
    result = {'free_bytes': free, 'required_additional_bytes': required,
              'reserve_free_bytes': reserve, 'sufficient': free >= required + reserve}
    if not result['sufficient']:
        raise DownloadError(
            f'Недостатньо місця на диску ({parent.anchor or parent}): '
            f'вільно {free / 1024**3:.2f} GiB, потрібно '
            f'{(required + reserve) / 1024**3:.2f} GiB '
            f'(з них резерв {reserve / 1024**3:.2f} GiB). '
            'Звільніть місце або змініть папку даних SARVEX на інший диск.'
        )
    return result


def _strong_etag(value):
    return value if value and re.fullmatch(r'"[^"\r\n]+"', value) else None


class BurstDownloader:
    completion_status = 'ARCHIVE_COMPLETE_UNVALIDATED'

    def _check_content_type(self, content_type):
        if content_type not in {'application/zip', 'application/octet-stream', 'binary/octet-stream', 'application/x-zip-compressed'}:
            raise DownloadError('Expected ZIP bytes, not a login page or JSON error')

    def _check_filename(self, filename, returned):
        if not returned or returned == filename:
            return
        requested = _BURST_ZIP_NAME.fullmatch(filename)
        safe = _ASF_SAFE_ZIP_NAME.fullmatch(returned)
        if requested and safe:
            # ASF's ZIP extractor can name the response after its generated
            # single-burst SAFE instead of the catalog BURST granule. This
            # header is only a plausibility check: SAFE validation after the
            # transfer still checks the selected mission, orbit, polarization,
            # swath, dimensions, and burst timing against catalogue metadata.
            expected_pol = 'S' + requested.group('polarization')[0]
            nominal = datetime.strptime(requested.group('time'), '%Y%m%dT%H%M%S')
            latest_stop = (nominal + timedelta(seconds=1)).strftime('%Y%m%dT%H%M%S')
            if (safe.group('polarization') == expected_pol
                    and safe.group('start') == requested.group('time')
                    and safe.group('stop') in {requested.group('time'), latest_stop}):
                return
        raise IntegrityError('Returned burst filename does not match requested identity')

    def _verify_payload(self, path):
        with path.open('rb') as stream:
            if stream.read(4) not in {b'PK\x03\x04', b'PK\x05\x06'}:
                raise IntegrityError('Downloaded object is not a ZIP archive')

    def __init__(self, settings: DownloadSettings, *, client: httpx.Client | None = None,
                 credentials: Credentials | None = None,
                 response_budget: ResponseBodyBudget | None = None, progress=None, cancelled=None):
        self.progress = progress
        self.cancelled = cancelled or (lambda: False)
        self.settings = settings
        self.credentials = credentials or Credentials.from_environment()
        self._owned = client is None
        # Disable transparent netrc auth and redirects; credentials are host-scoped.
        self.client = client or httpx.Client(follow_redirects=False, trust_env=True)
        self.response_budget = response_budget or ResponseBodyBudget(settings.max_transfer_bytes)
        self._budget_hook = lambda response: self.response_budget.observe(response)
        self.client.event_hooks['response'].append(self._budget_hook)
        self.request_count = 0
        self.body_bytes = 0
        self._authenticated = False
        self._deadline = 0.0

    def close(self):
        if self._budget_hook in self.client.event_hooks['response']:
            self.client.event_hooks['response'].remove(self._budget_hook)
        if self._owned:
            self.client.close()

    def _remaining(self):
        if self.cancelled():
            raise InterruptedError("Завантаження призупинено або скасовано.")
        r = self._deadline - time.monotonic()
        if r <= 0:
            raise DownloadError('Download deadline exceeded')
        return r

    def _pause(self, response=None):
        delay = self.settings.poll_interval_s
        if response is not None:
            try:
                delay = max(delay, min(30, max(0, float(response.headers.get('retry-after', '0')))))
            except ValueError:
                pass
        if delay >= self._remaining():
            raise DownloadError('Retry would exceed download deadline')
        until = time.monotonic() + delay
        while time.monotonic() < until:
            self._remaining()
            time.sleep(min(0.2, max(0, until - time.monotonic())))

    @contextmanager
    def _request(self, url, *, method='GET', headers=None, content=None, bootstrap=False):
        """No sensitive redirect URL is returned or persisted."""
        current = url
        for _ in range(12):
            _allowed_redirect(current)
            self.response_budget.require_available()
            r = self._remaining()
            self.request_count += 1
            if self.request_count > self.settings.max_requests:
                raise DownloadError('Download request budget exceeded')
            request_headers = {'User-Agent': 'insar-monitor/0.3.0', 'Accept-Encoding': 'identity', **(headers or {})}
            host = urlsplit(current).hostname
            auth = None
            if bootstrap and self.credentials.token and host in {'sentinel1.asf.alaska.edu', 'datapool.asf.alaska.edu'}:
                request_headers['Authorization'] = 'Bearer ' + self.credentials.token
            if host == URS:
                if not (self.credentials.username and self.credentials.password):
                    raise AuthenticationRequired(
                        'Token bootstrap redirected to Earthdata login; use local username/password login to obtain an ASF session cookie',
                        reason_code='TOKEN_BOOTSTRAP_REQUIRES_LOGIN', auth_host=host,
                        auth_stage='ASF_BURST')
                auth = httpx.BasicAuth(self.credentials.username, self.credentials.password)
            timeout = httpx.Timeout(min(r, self.settings.read_timeout_s), connect=min(r, self.settings.connect_timeout_s))
            with self.client.stream(method, current, headers=request_headers, auth=auth, content=content,
                                    timeout=timeout, follow_redirects=False) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    if method != 'GET':
                        raise DownloadError('Provider redirected a non-GET authentication request')
                    location = response.headers.get('location')
                    if not location:
                        raise DownloadError('Provider redirect has no Location')
                    current = urljoin(current, location)
                    continue
                yield response
                return
        raise DownloadError('Too many provider redirects')

    def check_authentication(self):
        """Bounded cookie login only; no burst extraction/download request."""
        self._deadline = time.monotonic() + self.settings.deadline_s
        self.request_count = self.body_bytes = 0
        self.authenticate()
        return {'status': 'ASF_SESSION_ESTABLISHED', 'credential_mode': self.credentials.mode,
                'request_count': self.request_count, 'download_performed': False}

    def authenticate(self):
        if self._authenticated:
            return
        if self.credentials.mode == 'MISSING':
            raise AuthenticationRequired('EARTHDATA_AUTH_REQUIRED: configure EARTHDATA_TOKEN or a protected local .netrc')
        if self.credentials.mode == 'USERNAME_PASSWORD':
            # ASFSession.auth_with_creds() performs this request before the
            # OAuth redirect. Skipping it can yield URS HTTP 401 despite a
            # working browser login.
            with self._request(AUTH_TOKEN_URL, method='POST', bootstrap=True) as response:
                if response.status_code != 200:
                    reason_code = _classify_earthdata_error(response)
                    raise AuthenticationRequired(
                        f'Earthdata token bootstrap failed (HTTP {response.status_code})',
                        reason_code=reason_code, http_status=response.status_code,
                        auth_host=response.request.url.host, auth_stage='EARTHDATA_TOKEN')
                body = bytearray()
                for block in response.iter_raw():
                    self._remaining()
                    body.extend(block)
                    if len(body) > 128 * 1024:
                        raise AuthenticationRequired(
                            'Unexpected Earthdata token bootstrap body',
                            reason_code='BOOTSTRAP_BODY_LIMIT', auth_host=response.request.url.host,
                            auth_stage='EARTHDATA_TOKEN')
                try:
                    token_payload = json.loads(bytes(body).decode('utf-8'))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    raise AuthenticationRequired(
                        'Earthdata token bootstrap returned invalid JSON',
                        reason_code='BOOTSTRAP_RESPONSE_INVALID', auth_host=response.request.url.host,
                        auth_stage='EARTHDATA_TOKEN') from None
                if not isinstance(token_payload, dict) or not isinstance(token_payload.get('access_token'), str):
                    raise AuthenticationRequired(
                        'Earthdata token bootstrap returned no access token',
                        reason_code='BOOTSTRAP_TOKEN_MISSING', auth_host=response.request.url.host,
                        auth_stage='EARTHDATA_TOKEN')
            login_url = AUTH_URL
        else:
            # Legacy bounded metadata bootstrap for bearer-token mode.
            login_url = COOKIE_URL
        with self._request(login_url, bootstrap=True) as response:
            if response.status_code != 200:
                raise AuthenticationRequired(f'Earthdata bootstrap failed (HTTP {response.status_code})',
                                             reason_code='BOOTSTRAP_HTTP_ERROR', http_status=response.status_code,
                                             auth_host=response.request.url.host,
                                             auth_stage=('ASF_OAUTH_COOKIE' if self.credentials.mode == 'USERNAME_PASSWORD'
                                                         else 'ASF_BURST'))
            size = 0
            for block in response.iter_raw():
                self._remaining()
                size += len(block)
                if size > 1024**2:
                    raise AuthenticationRequired('Unexpected Earthdata bootstrap body',
                                                 reason_code='BOOTSTRAP_BODY_LIMIT',
                                                 auth_stage=('ASF_OAUTH_COOKIE' if self.credentials.mode == 'USERNAME_PASSWORD'
                                                             else 'ASF_BURST'))
        cookie = self.client.build_request('GET', 'https://' + EXTRACTOR + '/').headers.get('cookie', '')
        if 'asf-urs=' not in cookie:
            raise AuthenticationRequired('Earthdata bootstrap returned no usable asf-urs cookie',
                                         reason_code='ASF_SESSION_COOKIE_MISSING', auth_stage='ASF_OAUTH_COOKIE')
        self._authenticated = True

    def _paths(self, url, filename):
        key = hashlib.sha256((url + '\0' + filename).encode()).hexdigest()
        root = self.settings.cache_dir.resolve() / key
        if root.is_symlink():
            raise IntegrityError('Symlink cache entry refused')
        root.mkdir(parents=True, exist_ok=True)
        paths = [root / n for n in ('asset.zip', 'asset.part', 'partial.json', 'receipt.json')]
        if any(p.is_symlink() for p in paths):
            raise IntegrityError('Symlink cache file refused')
        return root, *paths

    def fetch(self, url: str, filename: str) -> dict:
        validate_source(url)
        if not re.fullmatch(r'S1_\d+_IW[123]_\d{8}T\d{6}_(VV|VH|HH|HV)_[A-Fa-f0-9]{4}-BURST\.zip', filename):
            raise DownloadError('Invalid expected burst ZIP filename')
        return self._fetch_validated(url, filename)

    def _fetch_validated(self, url: str, filename: str) -> dict:
        self._deadline = time.monotonic() + self.settings.deadline_s
        self.request_count = self.body_bytes = 0
        root, final, part, state_file, receipt_file = self._paths(url, filename)
        with file_lock(root / '.lock'):
            if final.exists():
                if not receipt_file.is_file():
                    raise IntegrityError('Cache archive has no completion receipt')
                receipt = json.loads(receipt_file.read_text())
                if (receipt.get('source_url') != url or receipt.get('filename') != filename
                        or receipt.get('status') != 'ARCHIVE_COMPLETE_UNVALIDATED'
                        or receipt.get('bytes') != final.stat().st_size
                        or receipt.get('sha256') != file_sha256(final)):
                    raise IntegrityError('Cache integrity check failed; no cached data accepted')
                if self.progress:
                    self.progress(receipt['bytes'], receipt['bytes'])
                return {**receipt, 'path': str(final), 'cache_hit': True, 'asset_response_body_bytes': 0,
                        'request_count': 0, 'resumed_from_bytes': 0, 'resume_requested_from_bytes': 0,
                        'response_body_budget': self.response_budget.receipt()}
            check_disk(root, self.settings.max_archive_bytes, self.settings.reserve_free_bytes)
            logger.info('burst_archive_download_started')
            try:
                self.authenticate()
                return self._download(url, filename, final, part, state_file, receipt_file)
            except httpx.TransportError as exc:
                raise DownloadError(f'ASF transfer unavailable ({type(exc).__name__}); no data substituted') from None

    def _load_partial(self, url, part, state_file):
        if not part.exists() or not state_file.exists():
            # An uncommitted partial is not resumable and is owned by this entry.
            part.unlink(missing_ok=True); state_file.unlink(missing_ok=True)
            return {}, 0
        state = json.loads(state_file.read_text())
        offset = state.get('bytes')
        if (state.get('source_url') != url or not isinstance(offset, int) or offset < 0
                or offset > self.settings.max_archive_bytes or part.stat().st_size < offset
                or file_sha256(part, offset) != state.get('sha256')):
            raise IntegrityError('Partial download checkpoint integrity failed')
        if (not _strong_etag(state.get('etag')) or not isinstance(state.get('total_bytes'), int)
                or state['total_bytes'] < offset):
            part.unlink(); state_file.unlink()
            return {}, 0
        # Discard bytes beyond the durable checkpoint after an abrupt termination.
        if part.stat().st_size != offset:
            with part.open('r+b') as f:
                f.truncate(offset)
        return state, offset

    def _download(self, url, filename, final, part, state_file, receipt_file):
        state, offset = self._load_partial(url, part, state_file)
        requested_from = offset
        resumed_from = 0
        failures, restart_416 = 0, False
        while True:
            self._remaining()
            requested_from = max(requested_from, offset)
            headers = {'Range': f'bytes={offset}-', 'If-Range': state['etag']} if offset else {}
            try:
                with self._request(url, headers=headers) as response:
                    status = response.status_code
                    if status == 202:
                        self._pause(response); continue
                    if status in {401, 403}:
                        raise AuthenticationRequired(f'ASF access denied (HTTP {status}); refresh Earthdata credentials',
                                                     reason_code='ASF_ACCESS_DENIED', http_status=status,
                                                     auth_stage='ASF_BURST')
                    if status in {429, 500, 502, 503, 504}:
                        failures += 1
                        if failures > self.settings.retries:
                            raise DownloadError(f'ASF returned HTTP {status}; retry budget exhausted')
                        self._pause(response); continue
                    if status == 416 and offset and not restart_416:
                        # Conservative restart, never infer completion from a 416 alone.
                        part.unlink(missing_ok=True); state_file.unlink(missing_ok=True)
                        state, offset, restart_416 = {}, 0, True
                        continue
                    if status not in {200, 206}:
                        raise DownloadError(f'ASF burst request returned HTTP {status}')
                    encoding = response.headers.get('content-encoding', 'identity').lower()
                    if encoding != 'identity':
                        raise DownloadError('Encoded response cannot be safely byte-resumed')
                    ctype = response.headers.get('content-type', '').lower().split(';')[0]
                    self._check_content_type(ctype)
                    disposition = Message(); disposition['content-disposition'] = response.headers.get('content-disposition', '')
                    returned_name = disposition.get_filename()
                    self._check_filename(filename, returned_name)
                    etag = _strong_etag(response.headers.get('etag'))
                    try:
                        length = int(response.headers['content-length']) if 'content-length' in response.headers else None
                    except ValueError:
                        raise IntegrityError('Invalid Content-Length') from None
                    if length is not None and length < 0:
                        raise IntegrityError('Negative Content-Length')
                    if status == 206:
                        cr = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('content-range', ''))
                        if not offset or not cr:
                            raise IntegrityError('Unsolicited or malformed partial response')
                        start, end, total = map(int, cr.groups())
                        if (start != offset or end != total - 1 or end < start
                                or (length is not None and length != end - start + 1)
                                or etag != state.get('etag') or total != state.get('total_bytes')):
                            raise IntegrityError('Content-Range or ETag does not match checkpoint')
                        resumed_from = offset
                    else:
                        total = length
                        resumed_from = 0
                        # If-Range not satisfied or Range ignored: replace, never append.
                        offset, state = 0, {}
                    if total is not None and total > self.settings.max_archive_bytes:
                        raise DownloadError('Archive exceeds configured size bound')
                    state = {'source_url': url, 'etag': etag, 'total_bytes': total}
                    if self.progress:
                        self.progress(offset, total)
                    digest = hashlib.sha256()
                    if offset:
                        with part.open('rb') as src:
                            for block in iter(lambda: src.read(1024**2), b''):
                                digest.update(block)
                    def checkpoint(stream):
                        stream.flush(); os.fsync(stream.fileno())
                        atomic_json(state_file, {**state, 'bytes': offset, 'sha256': digest.hexdigest()})
                    with part.open('ab' if offset else 'wb', buffering=1024**2) as stream:
                        checkpoint(stream)
                        checkpoint_at = disk_checked_at = offset
                        check_disk(part.parent, 0, self.settings.reserve_free_bytes)
                        try:
                            for block in response.iter_raw():
                                self._remaining()
                                self.body_bytes += len(block)
                                if (self.body_bytes > self.settings.max_transfer_bytes
                                        or offset + len(block) > self.settings.max_archive_bytes):
                                    raise DownloadError('Transfer/archive byte budget exceeded')
                                if total is not None and offset + len(block) > total:
                                    raise IntegrityError('Received more bytes than declared')
                                if offset - disk_checked_at >= 8 * 1024**2:
                                    check_disk(part.parent, len(block), self.settings.reserve_free_bytes)
                                    disk_checked_at = offset
                                stream.write(block); digest.update(block); offset += len(block)
                                if self.progress:
                                    self.progress(offset, total)
                                if offset - checkpoint_at >= self.settings.checkpoint_bytes:
                                    checkpoint(stream); checkpoint_at = offset
                        finally:
                            checkpoint(stream)
                    if total is not None and offset != total:
                        raise httpx.ReadError('Incomplete response body')
                    self._verify_payload(part)
                    receipt = {'status': self.completion_status, 'source_url': url, 'filename': filename,
                               'bytes': offset, 'sha256': digest.hexdigest(), 'etag': etag,
                               'asset_response_body_bytes': self.body_bytes, 'request_count': self.request_count,
                               'response_body_budget': self.response_budget.receipt(),
                               'resumed_from_bytes': resumed_from, 'resume_requested_from_bytes': requested_from, 'cache_hit': False,
                               'filename_header_checked': bool(returned_name),
                               'integrity_scope': 'LOCAL_SHA256_AND_HTTP_LENGTH_NOT_PROVIDER_SIGNATURE'}
                    # A crash between rename and receipt is detected on next open, not treated as a cache hit.
                    os.replace(part, final)
                    atomic_json(receipt_file, receipt)
                    state_file.unlink(missing_ok=True)
                    logger.info('burst_archive_received', extra={'count': offset})
                    return {**receipt, 'path': str(final)}
            except httpx.TransportError:
                failures += 1
                if failures > self.settings.retries:
                    raise
                state, offset = self._load_partial(url, part, state_file)
                self._pause()
