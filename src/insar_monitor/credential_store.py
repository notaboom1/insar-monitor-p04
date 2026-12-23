"""Short-lived and Windows-protected credentials for the local desktop UI."""
from __future__ import annotations

import ctypes
import base64
import json
import os
import re
import threading
from ctypes import wintypes


_TARGETS = {"earthdata": "SARVEX/InSAR Desktop/Earthdata",
            "earthdata_login": "SARVEX/InSAR Desktop/Earthdata Login"}
_TOKEN = re.compile(r"^[^\x00\r\n\t ]{12,4096}$")
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


class WindowsCredentialStore:
    """Use the current Windows user's Credential Manager; never fall back to files."""

    @staticmethod
    def _api():
        if os.name != "nt":
            raise RuntimeError("Protected Credential Manager storage is available only on Windows")
        advapi = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        advapi.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
        advapi.CredWriteW.restype = wintypes.BOOL
        advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                     ctypes.POINTER(ctypes.POINTER(_CREDENTIALW))]
        advapi.CredReadW.restype = wintypes.BOOL
        advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        advapi.CredDeleteW.restype = wintypes.BOOL
        advapi.CredFree.argtypes = [ctypes.c_void_p]
        advapi.CredFree.restype = None
        return advapi

    @staticmethod
    def _target(name: str) -> str:
        try:
            return _TARGETS[name]
        except KeyError:
            raise ValueError("Unsupported credential name") from None

    def get(self, name: str) -> str | None:
        api = self._api()
        pointer = ctypes.POINTER(_CREDENTIALW)()
        if not api.CredReadW(self._target(name), _CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
            error = ctypes.get_last_error()
            if error == _ERROR_NOT_FOUND:
                return None
            raise OSError(error, "Windows Credential Manager could not read SARVEX credentials")
        try:
            record = pointer.contents
            raw = ctypes.string_at(record.CredentialBlob, record.CredentialBlobSize)
            return raw.decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            raise OSError("Stored SARVEX credential could not be decoded") from None
        finally:
            api.CredFree(pointer)

    def set(self, name: str, value: str) -> None:
        api = self._api()
        raw = value.encode("utf-8")
        blob = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        target = self._target(name)
        credential = _CREDENTIALW()
        credential.Type = _CRED_TYPE_GENERIC
        credential.TargetName = target
        credential.CredentialBlobSize = len(raw)
        credential.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
        credential.Persist = _CRED_PERSIST_LOCAL_MACHINE
        credential.UserName = "SARVEX desktop user"
        if not api.CredWriteW(ctypes.byref(credential), 0):
            error = ctypes.get_last_error()
            raise OSError(error, "Windows Credential Manager could not save SARVEX credentials")

    def delete(self, name: str) -> None:
        api = self._api()
        if api.CredDeleteW(self._target(name), _CRED_TYPE_GENERIC, 0):
            return
        error = ctypes.get_last_error()
        if error != _ERROR_NOT_FOUND:
            raise OSError(error, "Windows Credential Manager could not remove SARVEX credentials")


def validate_secret(value: str) -> str:
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise ValueError("Credential must be 12–4096 non-whitespace characters")
    return value


def encode_earthdata_login(username: str, password: str) -> str:
    """Package credentials for the existing session or OS-protected vault."""
    if (not isinstance(username, str) or not isinstance(password, str)
            or not 1 <= len(username) <= 256 or not 1 <= len(password) <= 1024
            or any(ord(c) < 32 or ord(c) == 127 for c in username + password)
            or any(c.isspace() for c in username)):
        raise ValueError("Invalid Earthdata Login username or password")
    raw = json.dumps([username, password], ensure_ascii=True).encode("ascii")
    encoded = base64.b64encode(raw).decode("ascii")
    if len(encoded) > 4096:
        raise ValueError("Earthdata Login credentials are too long")
    return encoded


def decode_earthdata_login(value: str) -> tuple[str, str]:
    try:
        username, password = json.loads(base64.b64decode(value, validate=True))
        encode_earthdata_login(username, password)
        return username, password
    except (ValueError, TypeError, UnicodeError):
        raise ValueError("Stored Earthdata Login credentials are invalid") from None


class CredentialVault:
    """Per-process session secrets plus optional OS-protected persistent values."""

    def __init__(self, store: WindowsCredentialStore | None = None):
        self.store = store or WindowsCredentialStore()
        self._session: dict[str, str] = {}
        self._lock = threading.RLock()

    @property
    def protected_storage_available(self) -> bool:
        return os.name == "nt"

    def get(self, name: str) -> str | None:
        with self._lock:
            if name in self._session:
                return self._session[name]
            if not self.protected_storage_available:
                return None
            return self.store.get(name)

    def set(self, name: str, value: str, *, persist: bool) -> None:
        if name not in _TARGETS:
            raise ValueError("Unsupported credential name")
        value = validate_secret(value)
        with self._lock:
            if persist:
                self.store.set(name, value)
                self._session.pop(name, None)
            else:
                self._session[name] = value

    def delete(self, name: str) -> None:
        if name not in _TARGETS:
            raise ValueError("Unsupported credential name")
        with self._lock:
            self._session.pop(name, None)
            if self.protected_storage_available:
                self.store.delete(name)

    def status(self, name: str) -> dict[str, bool | str]:
        if name not in _TARGETS:
            raise ValueError("Unsupported credential name")
        with self._lock:
            persistent = self.store.get(name) is not None if self.protected_storage_available else False
            session = name in self._session
            return {"configured": session or persistent, "session_only": session and not persistent,
                    "session_override": session and persistent, "persistent": persistent,
                    "protected_store_available": self.protected_storage_available}
