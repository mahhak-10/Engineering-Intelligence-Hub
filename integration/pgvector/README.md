# Disposable PostgreSQL and pgvector integration fixture

This directory prepares a local Linux/amd64 fixture for separate Step 99.1.13C.2
approval. It uses synthetic data, roles and vectors. Normal pytest discovery
does not collect or launch the database cases. Docker Compose starts an idle
client. Run the topology guard and opt in explicitly before connecting.

## Image and wheel pins

Public registry manifests resolved these immutable Linux/amd64 digests:

| Image tag | Manifest index | Linux/amd64 image manifest |
| --- | --- | --- |
| `pgvector/pgvector:0.8.2-pg16-bookworm` | `sha256:00ba258a66dac104fd5171074a0084462a64a1369d8513f3d0a634e2f24d15bc` | `sha256:6d5c7b5aa3eb2098a2365f6d8cff723fded9e0e680757908b0b144b47f9c069c` |
| `python:3.10.22-slim-bookworm` | `sha256:5be5aaecb962a41567bc8041f1e9e3432cb085b037fe057f9a562630b2e4b370` | `sha256:db6ee5170ebce0f4d165af242e8e77addc08bd9ffc37e8b1815752cf027aa4f8` |

Both indices also advertise Linux/arm64. This configuration selects amd64.
The pure-Python test-client dependency lock pins verified PyPI wheel hashes.
An approved host-side download into a dedicated empty wheel directory is a
separate prerequisite. The isolated client installs from that read-only
wheelhouse with indexes disabled. No model, CA, credentials, Docker socket,
repository root, or frozen artifact directory is mounted.

## Approved execution procedure for Step 99.1.13C.2

The following commands require approval before execution. Run in Windows
PowerShell at the repository root. Choose a fresh empty local wheelhouse
outside the checkout. Use the host's approved Python 3.10. Use a separate
PowerShell session with no staging settings. Resource names derive from a
fresh ID. Docker Compose labels identify the two owned containers and their
internal network. The database data directory is tmpfs. The nonprivileged
client has a read-only root filesystem, no added capabilities, and writable
scratch only under /tmp.

```powershell
$env:EIH_FIXTURE_ID = 'eih-pg-fixture-' + [Guid]::NewGuid().ToString('N').Substring(0,12)
$env:EIH_FIXTURE_WHEELHOUSE = (Resolve-Path -LiteralPath $EmptyApprovedWheelhouse).Path
$FixtureCompose = @('--env-file','integration/pgvector/fixture.env','-f',
    'integration/pgvector/compose.yaml','--project-name',$env:EIH_FIXTURE_ID)
$databases = @(docker ps -a --filter "name=$env:EIH_FIXTURE_ID" --format '{{.Names}}')
$networks = @(docker network ls --filter "name=$env:EIH_FIXTURE_ID" --format '{{.Name}}')
if ($databases.Count -or $networks.Count) { throw 'Fixture name collision.' }
py -3.10 -m pip --isolated download --index-url https://pypi.org/simple --only-binary=:all: --require-hashes --no-deps --dest $env:EIH_FIXTURE_WHEELHOUSE -r integration/pgvector/requirements.lock
if ($LASTEXITCODE) { throw 'Fixture wheel preparation failed.' }
docker pull --platform linux/amd64 pgvector/pgvector:0.8.2-pg16-bookworm@sha256:6d5c7b5aa3eb2098a2365f6d8cff723fded9e0e680757908b0b144b47f9c069c
if ($LASTEXITCODE) { throw 'Fixture database image pull failed.' }
docker pull --platform linux/amd64 python:3.10.22-slim-bookworm@sha256:db6ee5170ebce0f4d165af242e8e77addc08bd9ffc37e8b1815752cf027aa4f8
if ($LASTEXITCODE) { throw 'Fixture client image pull failed.' }
docker compose @FixtureCompose up -d --wait --pull never
if ($LASTEXITCODE) { throw 'Fixture startup failed.' }
$fixtureDbIp = & integration/pgvector/verify-topology.ps1 -FixtureId $env:EIH_FIXTURE_ID
docker compose @FixtureCompose exec -T client python -m pip --isolated install --disable-pip-version-check --no-index --no-deps --require-hashes --find-links=/wheels --target=/tmp/dependencies -r /fixture/requirements.lock
if ($LASTEXITCODE) { throw 'Fixture dependency preparation failed.' }
docker compose @FixtureCompose exec -T -e EIH_FIXTURE_OPT_IN=1 -e "EIH_FIXTURE_DB_IP=$fixtureDbIp" client python -B /fixture/cases.py -v
```

Wait for PostgreSQL initialization before launching the cases. If a guard
fails, stop and inspect only this project's resource labels. The host guard
checks image pins, labels, network configuration, peers, mounts, published
ports and capabilities without inspecting container environment values. The
client requires an explicit opt-in, the expected hostname, no default route,
a verified private database IP, and matching database, role and fixture marker.
Only the fixture uses the synthetic, non-TLS local connection. Staging TLS and
identity helpers remain unchanged.

After preserving any requested results, verify Compose ownership and read
the network's labels from JSON. This avoids nested native argument quotes in
Windows PowerShell 5.1.

```powershell
docker compose @FixtureCompose ps -a
if ($LASTEXITCODE) { throw 'Fixture container inspection failed.' }
$labelJson = docker network inspect --format '{{json .Labels}}' "${env:EIH_FIXTURE_ID}_isolated"
if ($LASTEXITCODE) { throw 'Fixture network inspection failed.' }
$labels = $labelJson | ConvertFrom-Json -ErrorAction Stop
if ($labels.'com.docker.compose.project' -cne $env:EIH_FIXTURE_ID -or
    $labels.'com.docker.compose.network' -cne 'isolated') {
    throw 'Fixture network labels do not match this project.'
}
```

For a partial startup, verify any surviving resource's labels individually.
Then run `docker compose @FixtureCompose down` with the same recorded project.
Do not use a global prune or remove shared images. A fresh run requires a new
fixture ID and empty database storage.

## Coverage and cleanup authorization

Step 99.1.13 checkpoint validation passed 765 full offline tests, 358 focused
tests, and 21 of 21 disposable PostgreSQL integration cases on pgvector 0.8.1.
The approved Windows model matched 372 of 372 payloads byte for byte, and all 8 actual
model vectors survived the disposable database round trip. Both disposable
fixture projects were removed after ownership verification. Live staging
publication and frozen ablation execution remain pending.

Step 99.1.14B.2C passed 24 of 24 cases on PostgreSQL 16.14, pgvector 0.8.2,
and pg8000 1.31.5. The three added cases exercise the exactly reviewed
notification hook with pgvector in `public`, body-only drift, and an
additional relevant hook. The fixture also passed the signed-zero binary
round trip, isolated retrieval, rollback, and active/backup checks. The
publication path uses B-tree and GIN indexes and has no HNSW build step.

The integration cases exercise DDL, generated FTS columns, constraints,
indexes, exact row membership, vector serialization, parity and independent
expectations, privilege drift, event hooks, contention, stale inspection,
rollback, commit reconciliation, and snapshot-scoped retrieval. The fixture
also demonstrates PostgreSQL's restrictive drop with an outside dependency
and checks that the variant role cannot write either baseline relation.
Fixture role attestation is separate from staging authorization.

Legacy cleanup refuses all candidates without independently trusted full
identity. The existing legacy record cannot establish it. A future deletion
authorization must use an independently retained full variant digest, the
baseline and corpus digests, recipe and chunker identity, and expected row
membership. In PostgreSQL, lock and recheck namespace OID, owner, ACLs, exact
catalog contents and row evidence before restrictive deletion in the same
transaction. Add real tests for hostile namespace replacement, duplicate
prefixes, forged metadata, row substitution, concurrent alteration and
rollback on cross-schema dependencies before enabling that path. Frozen
ablation writes stay blocked. The fixture tests do not make that authorization
available in production.

## Separate approved-runtime model reproducibility plan

Verify model and tokenizer SHA-256 against the approved recipe. On the
approved Windows interpreter, record exact ONNX Runtime, tokenizers, NumPy,
Python and pg8000 versions, CPU provider, and relevant execution settings.
Without use of the embedding cache, run repeated independent sessions on
identical document and query strings. Include Unicode, line endings, empty
text policy, maximum length and truncation. Reproduce the actual 32-document
batch boundaries and final batch, then probe singleton and mixed-length
padding cases with identical focal strings. Compare component float32 bits,
including signed zero, and SHA-256 of big-endian vector payloads. On the
disposable database, compare exact round trips with pgvector's vector_send.
Record any batch- or platform-dependent difference and keep the gate closed
if the approved runtime does not reproduce exact payloads. This plan requires
separate permission to initialize the real model or derive frozen vectors.

### Step 99.1.13C.3 result

**PASS on the approved Windows x64 runtime.** Python 3.10.11, ONNX Runtime
1.23.2, NumPy 2.2.6 and tokenizers 0.23.3 matched the approved recipe. Both
asset SHA-256 hashes matched. The pinned client used CPUExecutionProvider
only, with sequential execution, all graph optimizations, runtime-default
thread counts, fallback disabled and no application cache.

Three independent Python processes initialized four ONNX sessions. The
eight synthetic inputs covered prose, technical documentation with CRLF and
leading and trailing spaces, Python, JavaScript, Unicode and punctuation,
511 tokens, exactly 512 tokens, and right truncation at 512. All 372 payload
comparisons were byte-exact, including repeated calls, reordering, identical
inputs, mixed lists of eight and sixteen, query singletons, and publication
preparation in groups of 32 plus a final singleton. The largest component
difference was zero. Raw norms ranged from 9.06372 to 9.29495 and the largest
unit-norm deviation was 8.49e-8. Every actual ONNX invocation had shape
`(1, sequence_length)` with no tokenizer padding. Multi-row padded ONNX
invocation is outside the supported pinned-client path and was not tested.

On the isolated PostgreSQL 16.12 / pgvector 0.8.1 fixture, pg8000 1.31.5
bound production-prepared JSON as a vector parameter. All eight temporary
rows returned `vector_send` bytes with the independently expected hashes.
A one-component sign change was detected and the other seven hashes stayed
exact. The fixture created no persistent benchmark publication.

This result is specific to the tested Windows host and recipe. The upstream
ONNX export revision and provenance of any historical database vectors
remain unverified. Full frozen-corpus inference and staging remain separate
approval steps. Keep the live gate closed.
