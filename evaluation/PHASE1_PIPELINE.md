# Phase 1 evaluation pipeline

Phase 1 runs the frozen retrieval benchmark (45 questions: 33 answerable and 12 unanswerable), compares vector, keyword and hybrid modes, then evaluates 18 isolated chunk/retrieval variants. The production default remains vector retrieval.

## What writes data

- `evaluation.run_eval` reads questions/corpus and the selected database chunks, and writes JSON/Markdown plus resumable progress files under ignored `evaluation/results/`. Its retrieval queries are read-only.
- `evaluation.run_ablation --run` builds chunk files, creates one `abl_<8-hex>` schema per variant, inserts that variant's chunks and identity metadata, runs evaluation, and appends completed results to shared `public.eval_runs`. `store_eval_run` uses INSERT only; it does not replace or truncate prior evaluation history. Additional provenance is stored in the existing `config` JSON field (commit, schema, variant, model, fingerprints and timestamp); no database migration is implied.
- The preflight SQL in `scripts/run_phase1.ps1` is read-only and requires both `public.chunks` and `public.chunks_backup_20261106` to have exactly 641 rows.
- `--cleanup-schema abl_<8-hex> --confirm-cleanup` explicitly drops only the exact named ablation schema with CASCADE, after verifying it exists. Check the schema and its saved report first. Cleanup is never automatic.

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

Answer evaluation requires `LLM_API_KEY` or `OPENAI_API_KEY`, an HTTPS
`LLM_BASE_URL`, `JUDGE_MODEL`, and finite nonnegative answer/judge per-1K
pricing values. Existing answer and judge retry loops bound the theoretical
requests to at most four HTTP attempts per question per role; there is no
configurable total-request cap, hard token cap, or hard spending enforcement.
Reported token counts and costs are estimates and are not a budget guarantee.
`run_answer_eval --staging` validates the provider configuration and then
refuses to create clients or connect until a separately approved request,
token, and spending control is implemented. The held-out model-assisted
staging path is blocked for the same reason; retrieval-only evaluation remains
available after database target validation.

Evaluation answers and other external content may be exported as raw Markdown.
Treat exported Markdown as untrusted input: downstream Markdown/HTML renderers
must disable raw HTML or sanitize the rendered output, and must validate links.
The application's own renderer has separate protections; those do not apply
to external rendering or the downloaded raw Markdown.
