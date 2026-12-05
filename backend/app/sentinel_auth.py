"""Local CDSE refresh-token vault and backend-only access-token lifecycle."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import json
from math import isfinite
import os
from pathlib import Path
from threading import Lock
from time import monotonic, time
from uuid import uuid4

import httpx

from .sentinel_catalog import access_token, fail

IDENTITY = 'https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect'
VAULT_PATH = Path(__file__).resolve().parents[2] / 'backend/storage/cdse-auth/refresh.dpapi'
CLIENT_ID = 'cdse-public'


class DataBlob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_char))]


def dpapi(data, *, encrypt):
    if os.name != 'nt':
        raise OSError('Windows DPAPI required')
    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    local_free = kernel32.LocalFree
    local_free.argtypes = [ctypes.c_void_p]
    local_free.restype = ctypes.c_void_p
    transform = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    transform.argtypes = [ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob)]
    transform.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(data)
    source = DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = DataBlob()
    if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError('Windows DPAPI operation failed')
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        local_free(result.data)


class WindowsVault:
    def __init__(self, path=VAULT_PATH):
        self.path = path

    def version(self):
        try:
            return self.path.stat().st_mtime_ns
        except FileNotFoundError:
            return None

    @contextmanager
    def transaction(self):
        if os.name != 'nt':
            raise OSError('Windows DPAPI required')
        import msvcrt

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix('.lock').open('a+b') as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)

    def read(self):
        record = json.loads(dpapi(self.path.read_bytes(), encrypt=False))
        if not isinstance(record, dict):
            raise ValueError('Invalid vault record')
        token = record['refresh']
        if token is not None and not valid_token(token):
            raise ValueError('Invalid vault token')
        return token, record.get('expires')

    def write(self, token, expires=None):
        protected = dpapi(json.dumps({'refresh': token, 'expires': expires}).encode(), encrypt=True)
        temporary = self.path.with_suffix(f'.{uuid4().hex}.tmp')
        try:
            with temporary.open('xb') as output:
                output.write(protected)
                output.flush()
                os.fsync(output.fileno())
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)


def valid_token(value):
    return isinstance(value, str) and 16 <= len(value) <= 16384 and value.isascii() and all(
        33 <= ord(char) <= 126 for char in value)


def duration(value):
    if type(value) not in (int, float) or not isfinite(value) or value < 0:
        raise ValueError('Invalid token lifetime')
    return float(value)


ERRORS = {
    'unconfigured': (503, 'CDSE_UNCONFIGURED', '请在本机配置 CDSE 安全凭据'),
    'reauth_required': (401, 'CDSE_REAUTH', 'CDSE 凭据已失效，请在本机重新授权'),
    'unavailable': (502, 'CDSE_IDENTITY_UNAVAILABLE', 'Copernicus 认证服务暂不可用，请稍后重试'),
    'config_error': (503, 'CDSE_AUTH_CONFIG', '无法使用本机加密凭据，请确认 Windows 用户并重新配置'),
}


class TokenService:
    def __init__(self, vault, *, transport=None, clock=monotonic, utc=time):
        self.vault = vault
        self.transport = transport
        self.clock = clock
        self.utc = utc
        self.lock = Lock()
        self.cached = ''
        self.valid_until = 0.
        self.version = None
        self.last_success = None
        self.last_refresh = None
        self.failure = None
        self.failure_until = 0.
        self.refreshing = False

    def _usable(self):
        return bool(self.cached and self.clock() < self.valid_until)

    def status(self):
        try:
            version = self.vault.version()
        except OSError:
            return self._snapshot('config_error', 'windows_dpapi')
        if self.refreshing:
            return self._snapshot('refreshing', 'windows_dpapi')
        if version is None and not access_token():
            return self._snapshot('unconfigured', None)
        source = 'windows_dpapi' if version is not None else 'process_access_token'
        if self.version == version:
            if self.failure and self.clock() < self.failure_until:
                return self._snapshot(self.failure, source)
            if self._usable():
                return self._snapshot('authenticated', source)
        return self._snapshot('unauthenticated', source)

    def _snapshot(self, status, source):
        return {'state': status, 'source': source, 'last_success_at': self.last_success,
                'last_refresh_at': self.last_refresh if source == 'windows_dpapi' else None,
                'access_usable_seconds': max(0, int(self.valid_until - self.clock())) if status == 'authenticated' else None,
                'message': ERRORS[status][2] if status in ERRORS else None}

    def _reject(self, state, *, retry_after=float('inf')):
        self.cached = ''
        self.failure = state
        self.failure_until = self.clock() + retry_after
        raise fail(*ERRORS[state])

    def _success(self):
        self.last_success = datetime.fromtimestamp(self.utc(), timezone.utc).isoformat()

    def token(self, *, rejected=None):
        with self.lock:
            try:
                version = self.vault.version()
                if version != self.version:
                    self.cached = ''
                    self.failure = None
                    self.last_refresh = None
                    self.version = version
                if self.failure and self.clock() < self.failure_until:
                    raise fail(*ERRORS[self.failure])
                if version is None:
                    legacy = access_token()
                    if not legacy:
                        raise fail(*ERRORS['unconfigured'])
                    if rejected is not None and rejected == legacy:
                        self._reject('reauth_required')
                    return legacy
                if self._usable() and rejected != self.cached:
                    return self.cached
                self.refreshing = True
                with self.vault.transaction():
                    self.version = self.vault.version()
                    return self._refresh()
            except (OSError, ValueError, KeyError, TypeError):
                self._reject('config_error', retry_after=10)
            finally:
                self.refreshing = False

    def _refresh(self):
        refresh, expires = self.vault.read()
        if not refresh or (expires is not None and self.utc() >= expires):
            self._reject('reauth_required')
        started = self.clock()
        try:
            with httpx.Client(timeout=8, transport=self.transport, trust_env=False) as client:
                response = client.post(f'{IDENTITY}/token', data={
                    'client_id': CLIENT_ID, 'grant_type': 'refresh_token', 'refresh_token': refresh,
                })
        except httpx.HTTPError:
            self._reject('unavailable', retry_after=10)
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if response.status_code in (400, 401) and body.get('error') == 'invalid_grant':
            self.vault.write(None)
            self.version = self.vault.version()
            self._reject('reauth_required')
        if response.status_code in (400, 401, 403):
            self._reject('config_error', retry_after=30)
        if response.status_code != 200:
            self._reject('unavailable', retry_after=10)
        try:
            token = body['access_token']
            replacement = body.get('refresh_token', refresh)
            lifetime = duration(body['expires_in'])
            if not valid_token(token) or not valid_token(replacement) or lifetime == 0:
                raise ValueError('Invalid token response')
            refresh_lifetime = body.get('refresh_expires_in')
            if refresh_lifetime is not None:
                seconds = duration(refresh_lifetime)
                expires = self.utc() + seconds if seconds else None
        except (ValueError, KeyError, TypeError, OverflowError):
            self._reject('unavailable', retry_after=10)
        if replacement != refresh or refresh_lifetime is not None:
            self.vault.write(replacement, expires)
            self.version = self.vault.version()
        self.cached = token
        self.valid_until = started + lifetime - min(30, lifetime * .1)
        self.failure = None
        self._success()
        self.last_refresh = self.last_success
        return token

    def rejected(self, token):
        with self.lock:
            if token in (self.cached, access_token()):
                self._reject('reauth_required')
        raise fail(*ERRORS['reauth_required'])

    def test_connection(self):
        token = self.token()
        try:
            with httpx.Client(timeout=8, transport=self.transport, trust_env=False) as client:
                for attempt in range(2):
                    with client.stream('GET', f'{IDENTITY}/userinfo',
                                       headers={'Authorization': f'Bearer {token}'}) as response:
                        status = response.status_code
                    if status != 401:
                        break
                    if attempt:
                        self.rejected(token)
                    token = self.token(rejected=token)
        except httpx.HTTPError:
            status = 502
        if status == 403:
            raise fail(403, 'CDSE_FORBIDDEN', 'Copernicus 账号无访问权限')
        if status != 200:
            with self.lock:
                self._reject('unavailable', retry_after=10)
        with self.lock:
            if self.version is None:
                self.cached = token
                self.valid_until = self.clock() + 60
            self._success()
        return self.status()
