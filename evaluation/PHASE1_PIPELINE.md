# Phase 1 evaluation pipeline

The completed isolated benchmark covers three baselines, seven probes, and 18 ablations on 45 frozen questions. Start with the [release results and offline audit](summaries/isolated_retrieval_release.md). The historical runner below targets a different database layout with shared public tables. The app defaults to vector retrieval.

## What writes data

- `evaluation.run_eval` reads questions/corpus and the selected database chunks, and writes JSON/Markdown plus resumable progress files under ignored `evaluation/results/`. Its retrieval queries are read-only.
- `evaluation.run_ablation --run` builds chunk files, creates one `abl_<8-hex>` schema per variant, inserts that variant's chunks and identity metadata, runs evaluation, and appends completed results to shared `public.eval_runs`. `store_eval_run` uses INSERT only; it does not replace or truncate prior evaluation history. Additional provenance is stored in the existing `config` JSON field (commit, schema, variant, model, fingerprints and timestamp); no database migration is implied.
- The preflight SQL in `scripts/run_phase1.ps1` is read-only and requires both `public.chunks` and `public.chunks_backup_20261106` to have exactly 641 rows.
- `--cleanup-schema abl_<8-hex> --confirm-cleanup` refuses existing legacy variants before opening a connection. Existing run records lack the independently trusted full identity and membership needed for deletion. Frozen ablation cleanup remains blocked.

## Run requirements and order

Use the repo's `.venv310` Python and install `requirements.txt`. The frontend checks additionally require Node dependencies installed with `npm ci` in `frontend/`. Configure database credentials in the local environment; never put secrets in reports. From a clean committed tree run:

```powershell
.\.venv310\Scripts\python.exe -m pytest -q
cd frontend; npx tsc --noEmit; npm run lint; npm run test:e2e
cd ..
.\scripts\run_phase1.ps1
```

The runner saves `status.json` before it begins and updates it after each stage. Its run directory includes UTC milliseconds and a UUID suffix. Subprocesses have bounded timeouts; timeout termination is scoped to the process tree launched for that command. A dirty tree is still a hard stop for evaluation; the runner never commits, stashes or cleans changes. Dependency, test and frontend check results are recorded there. A database preflight failure means the configured database could not be reached or either protected table failed the 641-row integrity check. It stops before retrieval and ablation writes. The status artifact records the failure and output paths.

## Checkpoint resume

Progress files are named with a SHA-256-derived identity over mode, source cap, commit, question and corpus fingerprints, top-k, schema, run label, embedding model, hybrid parameters, corrections and chunk config. On restart, the evaluator resumes only if metadata is identical, saved records have the expected structure/types, and IDs exactly match a prefix of the frozen question list. Invalid, corrupt or unreadable checkpoints are logged and ignored; a fresh run starts. Valid checkpoints are retained after success to preserve auditability/resumability.

## Safe ablation reruns

The 18 variants cover chunk size (300/500/800), overlap (0/50/100), header prefix (on/off), top-k (3/5/8), per-source cap (none/1/2), plus vector 500/no-header, keyword-only, hybrid and hybrid-with-header comparisons. An existing deterministic `abl_<hash>` schema is never overwritten. Schema identity includes the built corpus fingerprint. Each new schema stores a small identity row alongside its chunks; reuse verifies that row, the actual chunk count, and the ordered chunk IDs/content hashes before checking the report. If the completed report exactly matches commit, config, schema, embedding model, corrections, question fingerprint and corpus fingerprint, the saved report is reused without another `public.eval_runs` insert. Otherwise the harness refuses the collision and leaves the schema intact; inspect its invocation record and report before deciding whether to recover or clean it. Per invocation, `evaluation/results/ablations/<run-id>/invocation.json` records completed variants, schemas created, and failure details. `evaluation/summaries/ablation_runs.jsonl` receives one row immediately after each completed variant, so earlier metrics survive a later failure. Reports are loaded from an exact expected filename in a unique invocation directory; `.progress.json` files are not candidates. A report must contain all 45 questions and match the commit, mode, label, schema, top-k, source cap, hybrid leg and available fingerprints before the `public.eval_runs` INSERT occurs.

Automated tests cover checkpoint validation, report validation/selection, schema name safety, schema collision detection, and write ordering using mocks. They do not connect to Supabase, prove provider behavior, run live retrieval metrics, execute full ablations, or validate deployment configuration. E2E browser tests mock the API and do not exercise a live LLM.

## Staging target guard and read-only preflight

### Verified frozen benchmark execution

Checkpoint validation passed 765 full offline tests, 358 focused tests,
21 of 21 disposable PostgreSQL cases, 372 of 372 byte-exact model comparisons,
and 8 of 8 actual model vector round trips. Ownership-verified cleanup of the
disposable fixtures completed. Live staging publication and frozen ablation
execution remain pending.

Step 99.1.13C.3 passed synthetic Windows CPU reproducibility and the
disposable PostgreSQL binary round trip. The approved client still encodes
and runs one unpadded sequence at a time, including inside the 32-document
publication loop. Keep the approved runtime and byte-exact vector contract.
See the [recorded reproducibility result](../integration/pgvector/README.md#step-99113c3-result).

The standalone staging preflight, retrieval evaluator and keyword diagnostic
accept `--frozen-benchmark --publication-sha256 <full-approved-digest>`.
The approved synthetic corpus publication selects `bench_89a0b6dee9d09b81`.
The previous `bench_38ed314c813d561b` and its version 3 staging plans are
historical. Local offline preview can inspect the approved draft before its
checkpoint; staging inspection and apply require a clean committed checkout,
fresh plan, and separate authorization. Historical judgments and evaluation
results cannot be treated as results for the revised corpus.
The explicit route excludes `--schema` and never selects public relations.
Application retrieval retains its existing public default. The standalone
preflight without flags retains its legacy public coverage checks.

The frozen route remains gated in code before staging configuration, model
initialization or I/O against a database. Changing the gate requires separate
review after the disposable integration checks below. The schema is awaiting
publication. The current verifier reuses the owner-only publication policy.
Approve the effective evaluation role and its PostgreSQL privileges before
enabling execution. A dedicated least-privilege reader requires an explicitly
reviewed catalog and ACL contract. The existing owner and administrator trust
assumptions still apply.

The connection adapter revalidates the clean committed local corpus and
approved recipe. It derives the expected 641 vectors independently from the
approved, hash-pinned model and tokenizer on CPU, with the embedding cache
disabled. This local work happens once per adapter, before opening a
transaction. The keyword diagnostic still requires this **publication proof**.
It does not construct a query embedding client. Vector and hybrid searches
also use the approved recipe for their query embeddings. The adapter owns and
lazily initializes that query client.

The current PowerShell runner starts 15 independent Python processes for
preflight, diagnostics and 13 sweeps. With 641 chunks each, it would derive
9,615 document vectors. A future single-process evaluator should construct one
run-scoped adapter, derive expectations from the pinned local assets, and
retain them in memory under the full publication, corpus and recipe identities.
Each operation must still independently check the active and backup vectors
against those expectations inside its own verified snapshot. Close each
transaction before provider work. Do not persist a database-driven expectation
cache or bypass resume identity checks. Keep the byte-exact comparisons.

Each operation uses its own staging connection and transaction. With pg8000
autocommit off, the first application SQL is
`SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY`. The adapter
checks the mode, verifies authorization and marker on that connection,
and checks the isolation level before inspecting the publication. The
existing staging helpers validate endpoint binding, TLS and roles. The same
transaction verifies the schema, table definitions, constraints and ACLs,
44 documents, 641 active and 641 backup rows, source coverage, text hashes,
generated search projections and finite unit-norm 384-dimensional vectors.
It compares both vector relations against the independently derived float32
wire hashes. Catalog, membership and parity inspection alone is structural
evidence. Even matching metadata and matching backups can both be forged.

The benchmark adapter exposes search, keyword counts, source lookup and
preflight as data-only operations. It validates primitive inputs, binds data
values as SQL parameters and materializes results before cleanup. Repository
code owns SQL templates, the driver cursor and transaction control. Python's
private methods mark the supported API boundary. Arbitrary code in the same
interpreter remains trusted.

Retrieval uses the verifier's cursor and snapshot. Both hybrid branches and
their final join use the approved relation. Repeatable read keeps ordinary
concurrent writes outside the operation's snapshot. Once read, the relations
also carry PostgreSQL read locks until rollback. Each new operation, including
before resume and before final output, must pass full verification again.
Calls do not share a run-long transaction. The runner rolls back and closes
after each operation, before any downstream provider call. Transaction
isolation and read locks must be confirmed against the real driver and server.
Privileged DDL, extension replacement, role changes and administrator activity
remain operational trust boundaries. Schedule a privileged-change freeze
during evaluation.

A missing or corrupt copy is a verification failure. The evaluation runner
has no repair path. Preserve the original namespace and its evidence. Any
recovery requires explicit write approval, trusted frozen artifacts and
independent rederivation from approved assets. If the content-addressed
namespace is occupied, review a distinct recovery identity and namespace with
an explicit link to the original publication. Do not reuse the occupied
namespace or change the approved digest convention implicitly.

Frozen progress files live beside the schema-specific reports. A saved
checkpoint must match the full baseline and recipe, frozen questions and
corrections, retrieval settings and fusion, provider/model labels, evaluation
commit, variant slot and report format version. This runner measures retrieval
without an answer-evaluation provider call or abstention threshold. Saved
question IDs must form a duplicate-free prefix of the current question set.
Rank records and corrected results are checked before reuse. Each report file
is replaced atomically. Comparisons check baseline and execution provenance
and require explicit experimental differences. Legacy recorded vector scores
are excluded from frozen summaries.

The Phase 1 PowerShell runner accepts
`-Staging -FrozenBenchmark -PublicationSha256 <full-approved-digest>`.
It requires a successful schema-scoped preflight with exact active and backup
counts before the diagnostic or any sweep. The manifest binds the publication.
Report validation checks the same route. The frozen runner stops before
legacy ablation writes.

`evaluation.run_ablation --frozen-benchmark --publication-sha256 <digest> --dry-run`
produces the 18 planned variant identities from the approved local baseline.
Each binds the full baseline publication, the chunking parameters and builder
version, retrieval parameters and approved embedding recipe, and an isolated
`abl_<8 lowercase hex>` namespace. The dry run validates the local baseline.
It cannot attest a database publication or existing variant. The frozen
variant runner uses another PostgreSQL instance with separate credentials
and volumes. Its reviewed plan binds 18 schemas to the builder checkpoint,
instance identities, exact membership and destination fingerprints. Apply
requires explicit digest approval. The run verifies active and backup rows
and vectors through guarded reader transactions. Unexpected schemas, hooks,
or destination drift fail closed. Variant deletion remains disabled.
Use the [operator commands](summaries/isolated_readonly_probes_2fc9e29.md)
to validate with disposable synthetic data and prepare a plan for approval.

Add `--isolated-evaluation --dry-run --review-content` to review the generated
chunks locally. The content review checks every source and chunk identity,
records the exact membership digest for each experiment, and reuses one build
per distinct chunking recipe. It uses the verified local tokenizer cache and
does not connect to PostgreSQL. Select the final modes after baseline results
are available. The resulting content evidence is input to a later variant
publication review.

### Offline provisioning preview

For persistent local evaluation, run
`powershell.exe -NoProfile -File .\integration\evaluation\prepare_persistent.ps1`
from the primary checkout. It uses the reviewed detached worktree, verifies
the pinned Docker image and loopback binding, bootstraps the database, and
prints a read-only plan digest. The Windows account's encrypted deployment
record and review plans live under `%LOCALAPPDATA%\EIH\isolated-evaluation`.
Reuse that record on restart and retain the named volume. Review the exact
instance, checkpoint, destination state, and plan digest before applying.

After publication approval and successful verification, run
`evaluation.run_eval` once each for `vector`, `keyword`, and `hybrid` with
`--isolated-evaluation --frozen-benchmark --publication-sha256 <digest>`.
Use a dedicated external `--output-dir` for the new baseline and leave older
reports in place. The runner verifies the namespace and independently checks
its stored vectors before scoring the frozen questions. Use these measured
modes when finalizing the ablation matrix.

The [recorded isolated baseline](summaries/isolated_baseline_2fc9e29.md) was
published and independently verified on PostgreSQL 16 with pgvector 0.8.2.
Vector is the benchmark winner. Keep the original results directory as
evidence. The read-only probe and manual answer workflows in that report use
separate outputs and preserve the baseline.

Run `python -B -m evaluation.provision_staging_corpus` from a checkout that
contains the utility for an **offline preview**. It checks the manifest, chunk
artifact, and questions against their Git blobs at HEAD, validates canonical
source paths and tracked filename casing, and reproduces the 641 chunk IDs and
content hashes across 44 sources. It requires all 28 sources referenced by the
45 frozen questions.

The preview reports the Git blob IDs and SHA-256 hashes of UTF-8 artifact bytes
with CRLF converted to LF. Other bytes and record order are preserved. The
corpus digest hashes a versioned, key-sorted JSON representation of those
identities. The embedding recipe contract fingerprints pinned model and
tokenizer bytes, provenance, processing and input conventions, dimensions,
provider, and dependency versions. When the reviewed approval file matches,
the preview reports the full publication identity and its validated
`bench_<16 lowercase hex>` name.

The preview opens no database or model and does not load credentials or write
files. It indicates that database access was not requested.

### Pinned embedding recipe candidate

The benchmark embedding path takes explicit ONNX and tokenizer paths, their
SHA-256 digests, and provenance descriptions. It loads only the verified bytes
with the CPU execution provider, disables provider fallback, and bypasses the
application embedding cache. The regular application path keeps its existing
assets and cache. The pinned path encodes exact document and query text without
prefixes, adds special tokens, truncates on the right to 512 tokens, and
L2-normalizes the 384-dimensional CLS vector. It accepts an empty batch and
rejects blank strings, invalid output shapes, and nonfinite or near-zero norms.

The Windows x64 candidate digest is
`1c6bda050d5b0a9bfb862b35dac78b831300ed2fd322e1b673d2695552300d34`.
It was computed with Python 3.10.11, ONNX Runtime 1.23.2, tokenizers 0.23.3,
and NumPy 2.2.6 from these verified local files:

| Asset | Size in bytes | SHA-256 |
| --- | ---: | --- |
| `models/bge-small-en-v1.5/onnx/model.onnx` | 133093490 | `828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35` |
| `tokenizer.json` from BAAI/bge-small-en-v1.5 snapshot `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a` | 711396 | `d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66` |

The provenance strings included in the digest are:

- Model: `Local BAAI/bge-small-en-v1.5 ONNX candidate; user-supplied SHA-256 verified; upstream export revision unverified`
- Tokenizer: `Local BAAI/bge-small-en-v1.5 Hugging Face snapshot 5c38ec7c405ec4b44b94cc5a9bb96e735b38267a; user-supplied SHA-256 verified`

The synthetic CPU check used four inputs. The model accepted three rank-two
integer tensors and returned `last_hidden_state` with shape `[batch, tokens, 384]`.
The long input truncated to 512 tokens. All raw CLS norms were nonzero, the
largest unit-norm error was about `5.38e-8`, and identical text had maximum
elementwise delta `0.0` at an absolute tolerance of `1e-6`.
The upstream ONNX export revision and historical embedding equivalence remain
unverified. The Windows recipe is approved for this newly fingerprinted
baseline in `evaluation/approved_benchmark_recipe.json`. The two approved
digests are pinned by the loader. Any change to the recipe or corpus requires
a new review. This approval authorizes neither staging access nor publication.

### Guarded corpus provisioning

The following modes describe the interface. Do not run inspection or apply
against a real database until separately authorized and the disposable
database integration gates below have passed.

```text
python -B -m evaluation.provision_staging_corpus
python -B -m evaluation.provision_staging_corpus --inspect-staging --plan-out <new-plan.json>
python -B -m evaluation.provision_staging_corpus --apply --plan <plan.json> --approve-plan-sha256 <digest>
```

Inspection and apply require a clean committed checkout and the explicitly
configured authorized staging session pooler. Dotenv is disabled. Both modes
verify the database, roles, TLS and marker on the connection they use.
Inspection verifies a repeatable-read, read-only transaction and writes a
new local plan file. Keep the plan outside the tracked checkout or under an
ignored output directory.

Inspection rejects unauthorized broad readers, broad writers, and roles that
can use or assume the publication owner before it inspects the destination.
This check needs no benchmark relations or embeddings. Apply checks again
in a separate verified read-only transaction before loading embeddings and
on the write connection before any publication DDL. No managed-platform role
exception is enabled. Post-insert verification failures report fixed invariant
codes, a verification stage and aggregate counts. Rollback acknowledgement
and cleanup failures are reported without replacing the primary error.

The [fictional incident candidate](INCIDENT_CORPUS_PROVENANCE.md) has a new
corpus identity and awaits separate approval. Its review-only command writes
no plan and opens no database connection. The historical approval remains
bound to the prior corpus.

The plan binds the Git checkpoint, corpus and recipe digests, model and
tokenizer digests, publication digest, schema, target, membership, and the
observed destination and DDL-hook fingerprints. Its approval digest is SHA-256 of sorted,
compact, ASCII-escaped JSON without a trailing newline. File formatting and
timestamps do not enter the digest. Plans contain path and record identities,
counts, and conflicts. They omit document bodies, vectors, credentials and
marker values. Inspection checks stored membership, parity, and metadata.
Its plan explicitly records that independent embedding verification has not
occurred. A conflict plan is for review only.

Apply revalidates the plan and checkout and checks the local assets and recipe
before independently preparing embeddings for a new or existing destination.
No shared application cache is used. Preparation occurs before opening the
write connection or acquiring database locks. Apply
verifies a writable transaction and connection-bound staging identity, then
takes a transaction-scoped advisory lock for the publication digest prefix.
An existing candidate's tables are locked in SHARE mode before the final
state check. A changed fingerprint, held lock, partial schema, or conflicting
full publication digest stops the operation.

The hook gate inventories `pg_event_trigger` and the bound functions, including
their exact UTF-8 body hashes. Plan version 4 binds the inventory fingerprint,
hook policy, and recognized hooks. The session must use `session_replication_role=origin`, have
catalog SELECT access, and have event triggers enabled when the server exposes
that setting. Origin and always hooks on DDL start or end block apply when
unfiltered or tagged for this loader's schema, table, index or privilege DDL.
Disabled, replica-only and unrelated hooks still enter the fingerprint.
The loader does not issue drop, rewrite or login commands. Login hooks can
run when the session opens and must be covered by the database administrator's
operational review.

The only exception is the reviewed Supabase `pgrst_ddl_watch` notification
hook. It must be an origin-enabled, unfiltered `ddl_command_end` trigger.
The trigger and `extensions.pgrst_ddl_watch()` function must be owned by
`supabase_admin`. The verifier checks the zero-argument PL/pgSQL event-trigger
signature, invoker mode, exact empty `search_path`, volatility, parallel
safety and other function attributes. It compares the stored body's raw
UTF-8 SHA-256 against the checked-in reviewed hash. No SQL normalization or
destination-derived pin is used. The full check runs on the publication
connection immediately before any DDL. Additional relevant hooks block apply.
The loader does not alter hooks. A privileged session could still
change the catalog after the final check. Administrators must keep trigger,
function, role, and privilege changes quiescent during publication. The
cooperative advisory lock does not enforce that freeze.

The pre-remediation staging plan is obsolete. After review and a separately
approved checkpoint, synchronize the evaluation worktree, run a new read-only
inspection, and verify that only the reviewed platform hook is recognized and
no unapproved relevant hooks remain. Approve the digest printed by that fresh
inspection. Do not edit the old plan or substitute its raw file hash.

The only write destination is the selected benchmark schema. The loader creates
44 canonical document keys, 641 active chunks, an exact 641-row backup, and a
single metadata row binding the full digests, counts, and content fingerprints.
Both chunk relations have 384-dimensional vectors and generated English and
simple text-search columns. The active relation has source and FTS indexes.
The loader compares persisted chunk identities, metadata, text hashes and
binary vector hashes against the prepared rows, verifies backup parity,
constraints and permissions, and commits only after validation. Public application tables
are outside the loader's SQL. There are no overwrite or cleanup modes.

A fresh plan for a complete destination results in a no-op only after both
locked relations match independently derived expectations, keyed by the
canonical chunk ID and content hash. Comparison is byte-exact pgvector binary
payload equality via SHA-256. The payload is a big-endian 16-bit dimension of
384, a zero reserved field, and 384 big-endian IEEE 754 binary32 values.
Finite unit-norm validation is separate. There is no per-component tolerance
or equivalence between distinct float32 bit patterns. If an approved runtime
on different hardware yields different float32 values, reuse fails closed.
Database metadata alone does not attest model provenance. An
old insertion plan becomes stale after publication. After any uncertain commit,
inspect first and obtain fresh approval for a new plan if needed. An insertion
or validation failure rolls back. Connection closure is attempted even when
rollback fails.

Publication checks primary keys, the document foreign keys and their exact
targets for both chunk relations, and the metadata singleton check. It
requires validated, enforced constraints and enabled foreign-key triggers.
Unexpected constraints or inheritance block publication and reuse.

Publication revokes PUBLIC access and rejects non-owner schema, relation,
or column grants, including unexpected default grants. Separate catalog
queries reject effective access or role assumption for non-owner,
non-superuser principals, including inherited privileges and access through
the predefined broad read/write roles. The predefined capability roles
themselves, the owner, and superusers retain PostgreSQL privileges. This
policy intentionally permits no ordinary evaluator access yet. A dedicated
evaluator and an explicit read-only permission policy require separate
administrative review. The loader creates no roles and grants no privileges.

The [disposable integration fixture](../integration/pgvector/README.md) is prepared for separate approval. It uses PostgreSQL 16 with
`pgvector/pgvector:0.8.2-pg16-bookworm`, pinned to its verified Linux/amd64 manifest, with the extension installed in `extensions`. Use a private
Docker network without egress or published ports, synthetic credentials,
and a test-only connection adapter. Keep the staging target guard unchanged.
Test pg8000 access modes, schema and table locks with competing sessions,
constraint drift, owner/default ACLs, role inheritance and assumption, and
the predefined broad-access roles. Verify float32 binary round trips,
substitution of both vector relations plus recomputed metadata, and exact
active/backup parity. Add a relevant DDL event trigger that attempts to write
a seeded public sentinel. Verify rejection before DDL and an unchanged
sentinel and upload rows. Exercise partial-insert rollback and lost-commit
recovery with fresh independent verification. Test the operational
privileged-change freeze separately from cooperative lock contention.
Extend that integration fixture to exercise the verified reader with actual
pg8000. Verify the first application statement, `SHOW` results, rollback on
every path, and same-connection role/marker and TLS failure handling. Seed
similarly named public, benchmark and variant rows and verify isolation for
both hybrid legs, with pgvector outside the default search path. In a second
session, write before verification, commit after verification but before
retrieval, and attempt concurrent DDL or a destructive table operation. Check
that verified reads remain snapshot-consistent or abort, and a new operation
rejects drift. Exercise missing or changed backup, constraint and grant drift,
fingerprinted resume after a failed operation, and comparison refusal after
changing an undeclared setting. Before enabling variants, approve a distinct
writer and test grants, cross-schema dependencies, collision refusal,
independent vector checks, safe cleanup, and a baseline/backup sentinel check
before and after all experiments. Exercise operator controls for privileged
activity and verify no write or commit can flow through the reader.

Mocked tests do not establish actual PostgreSQL privilege, locking, or
transaction behavior. Do not pull or start the fixture without approval.

Live evaluation entrypoints accept `--staging`. Before creating a database
connection or provider client, this mode disables dotenv loading and requires
`EIH_STAGING_DATABASE_URL` to identify the authorized project
`mwkbmmtispqsqykfajiq`. A conflicting `DATABASE_URL` or PostgreSQL connection
override is rejected. The driver revalidates the exact URL it consumes, bypasses
the application connection pool in staging mode, and requires certificate and
hostname verification with the repository Supabase CA certificate.

Supported URL shapes are the Supabase direct endpoint
`postgresql://postgres:<encoded-password>@db.<project-ref>.supabase.co:5432/postgres`
and shared session pooler
`postgresql://postgres.<project-ref>:<encoded-password>@aws-<index>-<region>.pooler.supabase.com:5432/postgres`.
For session mode, copy the exact pooler host from Supabase; the generic pooler
host does not identify a project. Only the exact authorized project reference
in the direct hostname or the pooler username is accepted. Transaction-pooler
and custom-role formats are unsupported. URL validation is a configuration
gate, not proof of the database reached.

Run `python -m evaluation.staging_preflight` from a clean committed tree after
setting the staging URL in the process environment. The command performs
`SET TRANSACTION READ ONLY` as the first statement in the transaction opened
by pg8000, verifies the resulting mode with `SHOW transaction_read_only`,
requires an authenticated TLS session and matching database
and role identity, then checks required tables, the vector extension, the
384-dimensional embedding column, document/chunk counts, missing embeddings,
benchmark expected-source coverage, and repository/document-type distributions.
It always rolls back and never writes evaluation rows or modifies the database.
Unexpected failures report a fixed operation label and an exception class,
without raw driver error text or connection details. Cleanup failures fail the
preflight and preserve any earlier failure.
The preflight verifies read-only mode before calling the shared identity
guard. The guard checks the endpoint recorded during TLS connection setup
and queries database, role, and applicable marker evidence on that same
connection. It closes its cursor. The caller owns the transaction and
connection. The stricter policy requires a marker-verified session pooler.
The client TLS version is captured from the TLS socket created by pg8000, whose
verified SSL context requires the repository CA, hostname verification, and
TLS 1.2 or newer. `pg_stat_ssl` is retained only as server-side diagnostic
metadata; a missing row does not establish client TLS. For a direct endpoint,
the client TLS socket terminates at PostgreSQL. For a session pooler, it verifies
the client-to-pooler connection; PostgreSQL-side TLS metadata describes the
separate pooler-to-database leg, which this client cannot independently verify.
The session-pooler username `postgres.<project-ref>` is a Supavisor routing
identifier; PostgreSQL may report the authenticated database role as the
underlying `postgres` role instead. The guard validates the routing username
and pooler host, then requires `session_user` and `current_user` to be exactly
`postgres`. Because that generic role does not identify a Supabase project,
pooler preflight additionally requires a manually provisioned project marker
and a matching 32-byte random `EIH_STAGING_IDENTITY_MARKER`. Missing or
mismatched marker data fails closed. PostgreSQL does not return an independently
verifiable Supabase project reference, so this marker is an independent
configuration check, not a cryptographic attestation from Supabase. Direct
connections continue to require their project-specific hostname and
authenticated `postgres` role.

For session-pooler setup only, generate a unique marker for this staging
environment (for example with Python `secrets.token_urlsafe(32)`). Set it in
the evaluation process as `EIH_STAGING_IDENTITY_MARKER`, and manually run the
following SQL in the authorized staging project's Supabase SQL Editor, replacing
`<GENERATED_MARKER>` with that exact value. Do not run this SQL against
production, commit the marker, or print it in logs:

```sql
CREATE SCHEMA eih_staging_identity AUTHORIZATION postgres;
REVOKE ALL ON SCHEMA eih_staging_identity FROM PUBLIC;
CREATE TABLE eih_staging_identity.project_identity (
    identity_key text PRIMARY KEY CHECK (identity_key = 'project'),
    project_name text NOT NULL CHECK (project_name = 'engineering-hub-staging'),
    project_ref text NOT NULL CHECK (project_ref = 'mwkbmmtispqsqykfajiq'),
    marker text NOT NULL CHECK (marker ~ '^[A-Za-z0-9_-]{43}$')
);
ALTER TABLE eih_staging_identity.project_identity OWNER TO postgres;
REVOKE ALL ON TABLE eih_staging_identity.project_identity FROM PUBLIC;
GRANT USAGE ON SCHEMA eih_staging_identity TO postgres;
GRANT SELECT ON TABLE eih_staging_identity.project_identity TO postgres;
INSERT INTO eih_staging_identity.project_identity
    (identity_key, project_name, project_ref, marker)
VALUES
    ('project', 'engineering-hub-staging', 'mwkbmmtispqsqykfajiq', '<GENERATED_MARKER>');
```

The marker is readable only by `postgres` (and database superusers); the
preflight reads it inside its existing read-only transaction and never returns
the marker in its report. It protects against accidental wrong-project
routing/configuration when staging and production markers differ. It does not
protect against an operator or compromised credential with `postgres`
superuser access, nor against deliberate copying of the marker into another
project. PostgreSQL does not provide an independently verifiable project
attestation through this connection, so retain the Dashboard host/username
check and do not proceed if project identity remains uncertain.

The PowerShell orchestration script accepts `-Staging`; it runs this preflight
before its existing read-only row-count check and propagates `--staging` to
retrieval and ablation child processes. Without that switch, its existing
non-staging behavior is unchanged.

For manual setup, use the Dashboard's **Connect** dialog and set the copied
connection URL as `EIH_STAGING_DATABASE_URL` in the evaluation process
environment (URL-encode reserved password characters). Also set
`PYTHON_DOTENV_DISABLED=1`; do not place the URL in a repository `.env` file,
pass it as a command-line argument, or print it. Use the `--staging` flag on
evaluation commands. The database guard rejects inherited production
`DATABASE_URL` values rather than falling back to them.

The staging and held-out provider paths remain blocked. The isolated answer
runner uses `--budget-preview` to bind a proposed run to the committed corpus,
reader instance, retrieval settings, and a fresh external output directory.
The preview makes no database or provider requests. Approval of its digest
is required before the paid run. The runner verifies the frozen publication,
uses text-only requests with no HTTP retry, and records provider token usage
and reserved attempts outside the checkout.

The 45-question proposal allows at most 90 answer and 90 judge requests,
including one rubric retry per role and question. Each request reserves the
full model context at the conservative input rate and limits completion to
1,024 tokens. The maximum estimated provider usage charge is $47.39 before
taxes at the reviewed standard rates. Reconfirm pricing and model availability
when approving a run. The provider has not been called during implementation.

Evaluation answers and other external content may be exported as raw Markdown.
Treat exported Markdown as untrusted input: downstream Markdown/HTML renderers
must disable raw HTML or sanitize the rendered output, and must validate links.
The application's own renderer has separate protections; those do not apply
to external rendering or the downloaded raw Markdown.
