import importlib.util
from pathlib import Path

import pytest


PATH = Path(__file__).resolve().parents[1] / "integration" / "pgvector"
SPEC = importlib.util.spec_from_file_location("eih_fixture_boundary", PATH / "boundary.py")
BOUNDARY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BOUNDARY)
IDENTITY = "eih-pg-fixture-123456789abc"
ENVIRONMENT = {"EIH_FIXTURE_ID": IDENTITY, "EIH_FIXTURE_OPT_IN": "1"}
ROUTES = "Iface Destination Gateway\neth0 000017AC 00000000\n"


@pytest.mark.parametrize(("env", "host", "routes", "ipv6"), [
    ({}, f"{IDENTITY}-client", ROUTES, ""),
    ({"EIH_FIXTURE_ID": IDENTITY}, f"{IDENTITY}-client", ROUTES, ""),
    (ENVIRONMENT, "host-workstation", ROUTES, ""),
    (ENVIRONMENT, f"{IDENTITY}-client", ROUTES + "eth0 00000000 010017AC\n", ""),
    (ENVIRONMENT, f"{IDENTITY}-client", ROUTES, "0" * 32 + " 00 flags eth0"),
    ({**ENVIRONMENT, "DATABASE_URL": "synthetic"}, f"{IDENTITY}-client", ROUTES, ""),
    ({**ENVIRONMENT, "EIH_STAGING_ENABLED": "synthetic"}, f"{IDENTITY}-client", ROUTES, ""),
    ({**ENVIRONMENT, "PGSERVICE": "synthetic"}, f"{IDENTITY}-client", ROUTES, ""),
])
def test_fixture_boundary_refuses_untrusted_environment(env, host, routes, ipv6):
    with pytest.raises(ValueError):
        BOUNDARY.validate_environment(env, host, routes, ipv6)


def test_fixture_boundary_accepts_only_explicit_internal_client():
    assert BOUNDARY.validate_environment(
        ENVIRONMENT, f"{IDENTITY}-client", ROUTES, "",
    ) == IDENTITY


def test_fixture_boundary_rejects_unknown_role_before_network(monkeypatch):
    monkeypatch.setattr(BOUNDARY.socket, "getaddrinfo", lambda *_: pytest.fail("resolved database"))
    with pytest.raises(ValueError, match="role"):
        BOUNDARY.connect("postgres")


def test_fixture_boundary_rejects_public_address_before_connect(monkeypatch):
    monkeypatch.setattr(BOUNDARY, "validate_environment", lambda *_: IDENTITY)
    monkeypatch.setattr(BOUNDARY.Path, "read_text", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(BOUNDARY.socket, "getaddrinfo", lambda *_: [(None, None, None, None, ("203.0.113.8", 5432))])
    with pytest.raises(ValueError, match="endpoint"):
        BOUNDARY.connect()
