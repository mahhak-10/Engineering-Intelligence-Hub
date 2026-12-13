"""Explicit fixture boundary. No connection is opened on import."""

import ipaddress
import os
from pathlib import Path
import re
import socket


DATABASE = "eih_fixture"
ROLES = {
    "fixture_admin": "fixture-admin-only",
    "fixture_owner": "fixture-owner-only",
    "fixture_app": "fixture-app-only",
    "fixture_variant": "fixture-variant-only",
}


def validate_environment(environ, hostname, ipv4_routes, ipv6_routes):
    if any(
        (key.upper().startswith("EIH_") and key not in {
            "EIH_FIXTURE_ID", "EIH_FIXTURE_OPT_IN", "EIH_FIXTURE_DB_IP",
        })
        or key.upper().startswith((
            "SUPABASE", "PG", "POSTGRES", "LLM_", "JUDGE_", "OPENAI_", "ANTHROPIC_", "AZURE_OPENAI_",
        ))
        or key.upper() == "DATABASE_URL"
        for key in environ
    ):
        raise ValueError("Fixture refuses inherited application connection settings")
    identity = environ.get("EIH_FIXTURE_ID", "")
    if (
        environ.get("EIH_FIXTURE_OPT_IN") != "1"
        or not re.fullmatch(r"eih-pg-fixture-[0-9a-f]{12}", identity)
        or hostname != identity + "-client"
    ):
        raise ValueError("Explicit opt-in and disposable client identity are required")
    ipv4 = [row.split() for row in ipv4_routes.splitlines()[1:]]
    ipv6 = [row.split() for row in ipv6_routes.splitlines()]
    if any(row[1] == "00000000" for row in ipv4) or any(
        row[0] == "0" * 32 and row[1] == "00" and row[-1] != "lo"
        for row in ipv6
    ):
        raise ValueError("Fixture client has a default network route")
    return identity


def connect(role="fixture_owner"):
    if role not in ROLES:
        raise ValueError("Unexpected fixture database role")
    identity = validate_environment(
        os.environ, socket.gethostname(),
        Path("/proc/net/route").read_text(encoding="ascii"),
        Path("/proc/net/ipv6_route").read_text(encoding="ascii")
        if Path("/proc/net/ipv6_route").exists() else "",
    )
    addresses = {
        item[4][0] for item in socket.getaddrinfo("db", 5432, socket.AF_INET, socket.SOCK_STREAM)
    }
    if len(addresses) != 1:
        raise ValueError("Fixture database must resolve to one IPv4 address")
    address = addresses.pop()
    if address != os.environ.get("EIH_FIXTURE_DB_IP"):
        raise ValueError("Unexpected fixture database endpoint")
    if not any(ipaddress.ip_address(address) in ipaddress.ip_network(block) for block in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    )):
        raise ValueError("Unexpected fixture database endpoint")

    from pg8000 import dbapi

    connection = dbapi.connect(
        host=address, port=5432, database=DATABASE, user=role, password=ROLES[role],
        ssl_context=False, timeout=10,
    )
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("""
                SELECT current_database(), current_user, session_user,
                       current_setting('cluster_name'), pg_catalog.host(inet_server_addr()), inet_server_port()
            """)
            if tuple(cursor.fetchone() or ()) != (DATABASE, role, role, identity, address, 5432):
                raise ValueError("Unexpected fixture database or role identity")
            cursor.execute("SELECT fixture_id FROM fixture_identity.marker")
            if [tuple(row) for row in cursor.fetchall()] != [(identity,)]:
                raise ValueError("Fixture identity marker mismatch")
        finally:
            cursor.close()
        connection.rollback()
        return connection
    except BaseException:
        connection.close()
        raise
