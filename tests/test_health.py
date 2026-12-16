import time
from pathlib import Path

import httpx
import pytest

from linkedin_mcp import server
from linkedin_mcp.api.client import LinkedInClient
from linkedin_mcp.auth.oauth import TokenStore

HealthSetup = tuple[TokenStore, list[httpx.Request], list[int]]


@pytest.fixture
def health_setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> HealthSetup:
    monkeypatch.setenv("LINKEDIN_CLIENT_ID", "id")
    monkeypatch.setenv("LINKEDIN_CLIENT_SECRET", "secret")
    store = TokenStore(tmp_path / "tokens.json")
    calls = []
    status = [200]

    def request(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status[0], json={"sub": "member"}, request=request)

    client = LinkedInClient(store=store, http=httpx.Client(transport=httpx.MockTransport(request)))
    monkeypatch.setattr(server, "_api", lambda: client)
    monkeypatch.setattr(server, "_health_token", None)
    monkeypatch.setattr(server, "_health_checked", 0.0)
    monkeypatch.setattr(server, "_health_valid", False)
    return store, calls, status


def test_health_guest_and_partial_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LINKEDIN_CLIENT_ID", raising=False)
    monkeypatch.delenv("LINKEDIN_CLIENT_SECRET", raising=False)
    assert server._authorization_healthy()
    monkeypatch.setenv("LINKEDIN_CLIENT_ID", "id")
    assert not server._authorization_healthy()


def test_health_expiry_revocation_recovery_and_token_change(
    health_setup: HealthSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, calls, status = health_setup
    assert not server._authorization_healthy()
    store.save({"access_token": "one", "expires_at": time.time() + 100})
    assert server._authorization_healthy()
    assert server._authorization_healthy()
    assert len(calls) == 1
    status[0] = 401
    monkeypatch.setattr(server, "_health_checked", time.monotonic() - server._HEALTH_INTERVAL)
    assert not server._authorization_healthy()
    assert not server._authorization_healthy()
    assert len(calls) == 2
    status[0] = 200
    store.save({"access_token": "two", "expires_at": time.time() + 100})
    assert server._authorization_healthy()
    assert len(calls) == 3
    store.save({"access_token": "two", "expires_at": time.time() - 1})
    assert not server._authorization_healthy()


def test_health_refreshes_expired_token(health_setup: HealthSetup, monkeypatch: pytest.MonkeyPatch) -> None:
    store, calls, _status = health_setup
    store.save({"access_token": "old", "expires_at": time.time() - 1})

    def refresh(_settings: object, token_store: TokenStore) -> str:
        token_store.save({"access_token": "new", "expires_at": time.time() + 100})
        return "new"

    monkeypatch.setattr("linkedin_mcp.api.client.maybe_refresh", refresh)
    assert server._authorization_healthy()
    assert len(calls) == 1


def test_health_retries_transient_failure_on_next_poll(
    health_setup: HealthSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, calls, status = health_setup
    store.save({"access_token": "one", "expires_at": time.time() + 100})
    status[0] = 500
    monkeypatch.setattr(time, "monotonic", lambda: 1.0)
    assert not server._authorization_healthy()
    status[0] = 200
    assert server._authorization_healthy()
    assert len(calls) == 2
