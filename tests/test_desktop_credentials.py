from insar_monitor.credential_store import CredentialVault, validate_secret

import pytest


class MemoryStore:
    def __init__(self):
        self.values = {}

    def get(self, name):
        return self.values.get(name)

    def set(self, name, value):
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


def test_vault_keeps_session_credentials_out_of_persistent_store(monkeypatch):
    monkeypatch.setattr(CredentialVault, "protected_storage_available", property(lambda self: True))
    store = MemoryStore()
    vault = CredentialVault(store)

    vault.set("earthdata", "earthdata-session-token", persist=False)
    assert vault.get("earthdata") == "earthdata-session-token"
    assert vault.status("earthdata")["session_only"] is True
    assert store.values == {}

    vault.set("earthdata", "earthdata-protected-token", persist=True)
    assert vault.get("earthdata") == "earthdata-protected-token"
    assert vault.status("earthdata")["persistent"] is True
    vault.delete("earthdata")
    assert vault.get("earthdata") is None


def test_validate_secret_rejects_short_or_whitespace_values():
    assert validate_secret("a-long-test-credential") == "a-long-test-credential"
    for value in ("short", "space is not allowed", "line\nbreak", None):
        try:
            validate_secret(value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"credential accepted unexpectedly: {value!r}")


def test_child_environment_limits_earthdata_token_to_asf_download_workers():
    from insar_monitor.desktop_jobs import _worker_environment

    base = {"PATH": "fixture", "EARTHDATA_TOKEN": "inherited"}
    stack = _worker_environment({"kind": "asf_stack"}, lambda: "credential-manager-token", base_environment=base)
    burst = _worker_environment({"kind": "asf_burst"}, lambda: "credential-manager-token", base_environment=base)
    assert stack["EARTHDATA_TOKEN"] == "credential-manager-token"
    assert burst["EARTHDATA_TOKEN"] == "credential-manager-token"
    assert "EARTHDATA_TOKEN" not in _worker_environment({"kind": "sbas"}, lambda: "never", base_environment=base)
    assert base["EARTHDATA_TOKEN"] == "inherited"
