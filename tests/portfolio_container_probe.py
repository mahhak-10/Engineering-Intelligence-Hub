"""Operator-only Docker probe using an internal network and a fresh tmpfs database."""
import concurrent.futures
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


IMAGE = os.getenv("PROBE_IMAGE", "eih-portfolio:prep-local")
ROOT = Path(__file__).resolve().parents[1]
STUB = '''
import asyncio
from backend.chat import OpenAICompatibleClient
async def stream(self, messages):
    yield '{"answer":"Seven '
    await asyncio.sleep(0.2)
    yield 'days [1].","citations":[1],"insufficient_evidence":false}'
OpenAICompatibleClient.stream_complete = stream
'''


def docker(*args, stdin=None, check=True, timeout=180):
    proc = subprocess.run(["docker", *args], input=stdin, capture_output=True,
                          encoding="utf-8", timeout=timeout)
    if check and proc.returncode:
        if args[0] == "run" and "--entrypoint" in args and stdin:
            print(proc.stdout, flush=True)
            for line in proc.stderr.splitlines():
                if line.startswith(("  File ", "AssertionError", "RuntimeError: readiness failed")):
                    print(line)
        raise RuntimeError(f"Docker {args[0]} failed (exit {proc.returncode})")
    return proc.stdout.strip() if check else proc


def certificate(folder):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "fixture-db")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("fixture-db")]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True).sign(key, hashes.SHA256()))
    (folder / "ca.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (folder / "server.key").write_bytes(key.private_bytes(serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def run(folder):
    network = "eih-demo-test-" + secrets.token_hex(6)
    db = network + "-db"
    web = network + "-web"
    reader = secrets.token_hex(24)
    visitor = secrets.token_hex(32)
    token = secrets.token_hex(32)
    certificate(folder)
    shutil.copy(ROOT / "deploy/demo/bootstrap.sql", folder)
    shutil.copy(ROOT / "deploy/demo/passages.csv", folder)
    (folder / "sitecustomize.py").write_text(STUB, encoding="utf-8")
    docker("network", "create", "--internal", network)
    containers = []
    try:
        containers.append(docker("run", "-d", "--network", network, "--network-alias", "fixture-db",
            "--name", db, "--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_DB=eih_portfolio",
            "-e", "POSTGRES_PASSWORD=" + secrets.token_hex(32), "-v", f"{folder}:/fixture:ro",
            "postgres:16.10-alpine", "sh", "-ec",
            "cp /fixture/server.key /tmp/demo.key; chmod 600 /tmp/demo.key; chown postgres /tmp/demo.key; "
            "exec docker-entrypoint.sh postgres -c ssl=on -c ssl_cert_file=/fixture/ca.pem -c ssl_key_file=/tmp/demo.key"))
        psql = ("exec", "-i", "-w", "/fixture", db, "psql", "-XAtq", "-U", "postgres", "-d", "eih_portfolio",
                "-v", "ON_ERROR_STOP=1")
        for _ in range(90):
            if docker("exec", db, "pg_isready", "-h", "127.0.0.1", check=False).returncode == 0:
                break
            time.sleep(1)
        cluster = docker(*psql, "-c", "select system_identifier from pg_control_system()")
        assert cluster.isdigit()
        def bootstrap(expected):
            return docker(*psql, "-v", "expected_cluster_id=" + expected, "-f", "bootstrap.sql",
                          stdin=reader + "\n" + reader + "\n", check=False)
        assert bootstrap("0").returncode != 0
        docker(*psql, "-c", "create schema previous_publication")
        assert bootstrap(cluster).returncode != 0
        docker(*psql, "-c", "drop schema previous_publication")
        assert bootstrap(cluster).returncode == 0
        def reserve(_):
            return docker(*psql, "-c", "set role eih_demo_reader; select portfolio.reserve()")
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            assert list(pool.map(reserve, range(6))).count("t") == 3
        # This is the disposable test database only.
        docker(*psql, "-c", "update portfolio.budget set minute_used=0, day_used=0")
        settings = {"DEMO_DATABASE_URL": f"postgresql://eih_demo_reader:{reader}@fixture-db/eih_portfolio",
                    "DEMO_VISITOR_PASSWORD": visitor, "DEMO_BACKEND_TOKEN": token, "LLM_API_KEY": secrets.token_hex(32),
                    "LLM_BASE_URL": "https://api.groq.com/openai/v1", "LLM_MODEL": "openai/gpt-oss-20b",
                    "DEMO_FRONTEND_ORIGIN": "https://demo.invalid", "EIH_DB_CA_PATH": "/test-ca.pem",
                    "PYTHONPATH": "/app:/stub"}
        env = [item for key, value in settings.items() for item in ("-e", key + "=" + value)]
        containers.append(docker("run", "-d", "--network", network, "--name", web, "--network-alias", "web",
            "--memory", os.getenv("PROBE_MEMORY", "512m"), "--memory-swap", os.getenv("PROBE_MEMORY", "512m"),
            "--cpus", os.getenv("PROBE_CPUS", "0.1"), "-v", f"{folder / 'ca.pem'}:/test-ca.pem:ro",
            "-v", f"{folder / 'sitecustomize.py'}:/stub/sitecustomize.py:ro", *env, IMAGE))
        # The peer client lives outside the measured application cgroup. No host ports are published.
        def peer(code, timeout=180):
            return docker("run", "--rm", "-i", "--network", network, "-e", "INVITE=" + visitor,
                          "--entrypoint", "python", IMAGE, "-", stdin=code, timeout=timeout)
        peer("""
import time, urllib.request
deadline = time.monotonic() + 240
while time.monotonic() < deadline:
    try:
        if urllib.request.urlopen('http://web:10000/healthz', timeout=3).status == 204: break
    except OSError: pass
    time.sleep(1)
else: raise RuntimeError('readiness failed')
""", timeout=275)
        listeners = docker("exec", web, "cat", "/proc/net/tcp", "/proc/net/tcp6")
        backend_sockets = [fields[1] for line in listeners.splitlines()
                           if len(fields := line.split()) > 3 and fields[3] == "0A"
                           and fields[1].endswith(":1F40")]
        assert backend_sockets == ["0100007F:1F40"], backend_sockets
        peak = lambda: round(int(docker("exec", web, "cat", "/sys/fs/cgroup/memory.peak")) / 2**20, 1)
        print("Ready peak MiB", peak(), flush=True)
        result = peer("""
import base64, http.client, json, os, socket
with socket.socket() as sock:
    assert sock.connect_ex(('web',8000)) != 0
def send(path, *, auth=True, origin='https://demo.invalid', body=None, method=None, headers=None):
    c=http.client.HTTPConnection('web',10000,timeout=55)
    h={'Origin':origin,'Content-Type':'application/json'}
    if auth: h['Authorization']='Basic '+base64.b64encode(('visitor:'+os.environ['INVITE']).encode()).decode()
    h.update(headers or {})
    c.request(method or ('GET' if body is None else 'POST'),path,body=body,headers=h)
    return c.getresponse()
pages = {
    '/demo': [b'What would you like to understand?'],
    '/demo/dashboard': [b'Workspace pulse', b'87.88%', b'77.27%'],
    '/demo/library': [b'Read-only library', b'demo/retries.md', b'demo/maintenance.md', b'demo/retention.md'],
}
for p, labels in pages.items():
    assert send(p,auth=False).status==401, p
    assert send(p,auth=False,headers={'RSC':'1'}).status==401, p
    response=send(p)
    assert response.status==200 and 'no-store' in response.getheader('Cache-Control'), p
    html=response.read()
    assert all(label in html for label in labels), p
    assert send(p,body=b'{}').status==404, p
for p in ['/dashboard','/library','/conversations','/documents','/documents/upload',
          '/sources/example','/docs','/redoc','/openapi.json','/health','/chat/stream',
          '/_next/image','/demo/library/extra','/api/demo/documents']:
    for method in ['GET', 'POST']:
        assert send(p,method=method).status==404, (p,method)
payload=json.dumps({'question':'界'*600},ensure_ascii=False).encode()
assert send('/api/demo/chat',auth=False,body=payload).status==401
assert send('/api/demo/chat',origin='https://wrong.invalid',body=payload).status==403
assert send('/api/demo/chat',body=b'x'*4097).status==413
import time
# Start near the beginning of a fresh UTC calendar minute.
remaining = 60 - time.time() % 60
if remaining < 50:
    time.sleep(remaining + 1)
test_minute = int(time.time()) // 60
for i in range(3):
    assert int(time.time()) // 60 == test_minute, 'Quota test crossed minute boundary'
    print('Request', i+1, 'UTC minute', int(time.time())//60, flush=True)
    resp=send('/api/demo/chat',body=payload)
    print('HTTP status:', resp.status, flush=True)
    assert resp.status==200,resp.status
    body=resp.read()
    assert b'event: token' in body and b'event: final' in body and b'demo/' in body
print('Request 4 UTC minute', int(time.time())//60, flush=True)
resp=send('/api/demo/chat',body=payload)
print('Fourth request HTTP status:', resp.status, flush=True)
assert int(time.time()) // 60 == test_minute, 'Quota test crossed minute boundary'
assert resp.status==429,resp.status
assert resp.getheader('X-EIH-Demo-Limit') == 'quota'

def invalid_invitation():
    c=http.client.HTTPConnection('web',10000,timeout=10)
    try:
        c.request('GET','/demo',headers={'Authorization':'Basic aW52YWxpZDppbnZhbGlk'})
        r=c.getresponse()
        r.read()
        return r.status
    finally:
        c.close()

for _ in range(20):
    assert invalid_invitation() in (401,429)
assert invalid_invitation()==429
assert send('/demo').status==200
assert send('/healthz',auth=False).status==204
print('Invitation lockout regression passed')

print('Private port, invitation, route allowlist, origin, size, generation and quota checks passed')
""")
        print(result, "Combined peak MiB", peak(), flush=True)
        scan = """import os,pathlib
keys=['DEMO_VISITOR_PASSWORD','DEMO_BACKEND_TOKEN','LLM_API_KEY','DEMO_DATABASE_URL']
for p in pathlib.Path('/app/web/.next/static').rglob('*'):
 if p.is_file():
  data=p.read_bytes()
  assert all(os.environ[k].encode() not in data for k in keys)
print('Browser asset canary scan passed')"""
        print(docker("exec", web, "python", "-I", "-c", scan))
    except Exception:
        if len(containers) > 1:
            state = docker("inspect", "--format",
                "{{json .State}}", web, check=False)
            print("Container state:", state.stdout, flush=True)
            logs = docker("logs", "--tail", "80", web, check=False)
            print("Container stdout:", logs.stdout, flush=True)
            print("Container stderr:", logs.stderr, flush=True)
        raise
    finally:
        for cid in reversed(containers):
            docker("rm", "-fv", cid)
        docker("network", "rm", network)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="eih-demo-probe-") as temporary:
        run(Path(temporary))
