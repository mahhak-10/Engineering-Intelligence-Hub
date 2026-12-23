# Invitation-only portfolio demo

**Launch gate.** The hosted image pins Python 3.12.16. The research runtime remains unchanged. Launch requires a successful local container probe, a current shipped-image advisory scan, and hosted validation under the selected memory and CPU limits.

## Scope and operating cost

The browser authenticates to Next.js over HTTPS using an invitation password. Its fixed same-origin POST handler authenticates separately to FastAPI and streams the upstream SSE body. Next.js is the only listener exposed by the container. Its public /healthz returns status only. FastAPI listens exclusively on 127.0.0.1:8000, and the proxy uses a fixed loopback destination. Visitor questions stay within the request and go to Groq with at most two synthetic passages. The operator and invited visitors share one allowance. Anyone holding the invitation can exhaust that allowance. Rotate the invitation to revoke access.

The separate PostgreSQL database holds three fictional Beacon passages and one budget row. On startup the API verifies the login, database, restricted grants, exact passage names and bodies, and both asset digests. BGE embeds those three passages in memory. Each question uses CLS pooling, L2 normalization and exact inner-product ranking on those vectors. The process does not persist questions, embeddings of questions or answers. There are no conversation, upload, document-management or general SQL endpoints. The local research application's pgvector corpus and benchmark results are separate.

One worker admits one active chat. Both HTTP boundaries count actual body bytes (4 KiB), including chunked requests. Questions are capped at 600 characters and the provider prompt contents at 4 KiB UTF-8 plus provider framing. Each accepted call reserves from one atomic PostgreSQL row before inference. Fixed limits are 3 requests per calendar minute and 30 per UTC day, including failed generations. Each reservation permits one provider attempt with a 30-second stream deadline and at most 512 completion tokens (15,360/day). Keep the Groq project on a free-only plan with billing disabled. A provider 429 or unavailable quota database ends the request. Host bandwidth, database, and build quotas are separate.

The earlier **268.8 MiB** Linux peak RSS covers Python and ONNX alone. The hardened Trixie container measured 278.2 MiB at readiness and 312.9 MiB during the local regression workload. The container probe reads the whole application cgroup under 512 MiB and 0.1 CPU. If free sizing fails, try one 1 CPU/2 GB Render web service running the same loopback architecture (about $25/month plus database). A split deployment would require a public frontend on the same private network as a paid Render Private Service, starting at about $14/month for two 512 MB services only if each fits. Vercel alone cannot reach the loopback backend. [Render plans](https://render.com/docs/compute-plans) · [Pricing](https://render.com/pricing)

## Operator steps after approval

1. Create a dedicated empty PostgreSQL cluster and database named `eih_portfolio`. Obtain the new cluster system identifier through the trusted operator connection. Configure libpq service `eih-demo-bootstrap` with `sslmode=verify-full` and the provider CA. Connect as the new cluster administrator and run from `deploy/demo`:

   ```sh
   psql -X "service=eih-demo-bootstrap" -v expected_cluster_id=<verified-system-identifier> -f bootstrap.sql
   ```

   Bootstrap checks the cluster identifier and rejects existing application objects, custom schemas and other user databases before role creation. The reader receives passage SELECT and the fixed quota function. A dedicated NOLOGIN role owns the objects. The script prompts for the reader password. Neon may reject the hashed password produced by psql; use a supported provider password-setting workflow and verify reader authentication separately. Do not rerun a committed bootstrap. Hosted PostgreSQL must permit the catalog and role operations in this script.

2. Use the Render Docker Blueprint in this directory. Supply server-only `DEMO_VISITOR_PASSWORD` and `DEMO_BACKEND_TOKEN` as independent, randomly generated 32-byte secrets encoded in hex. Configure `DEMO_FRONTEND_ORIGIN` as the exact HTTPS URL, and `DEMO_DATABASE_URL` as `postgresql://eih_demo_reader:<encoded-password>@<verified-host>/eih_portfolio`. Use the installed Certifi CA bundle at `/usr/local/lib/python3.12/site-packages/certifi/cacert.pem`. Set a dedicated free-only Groq key in `LLM_API_KEY`. The Blueprint sets model/provider defaults. The image checks both BGE hashes at build and startup. No backend origin variable, cross-origin API or browser API secret is required.

3. Before deploying, build the local image as `eih-portfolio:prep-local` using `docker build --platform linux/amd64 -f deploy/demo/Dockerfile -t eih-portfolio:prep-local .` from a clean checkout. Run `python tests/portfolio_container_probe.py` with Docker and Python cryptography installed. The probe uses a fresh TLS fixture on an internal Docker network. Check cancellation through the hosted HTTPS edge before sharing an invite. The invitation uses HTTPS Basic authentication without application cookies, with exact-Origin CSRF checks on chat. The failed-authentication limit is process-local and global. The limiter rejects invalid credentials after the threshold but does not block valid credentials. This behavior passed the local regression probe. It is not comprehensive DDoS protection. Enable edge rate limits where available. Rotate the invitation to revoke access.

4. Confirm hosted /healthz, incremental SSE, cancellation, absence of backend ingress, quota persistence and memory headroom before inviting anyone. Suspend the service for rollback and rotate or revoke the invitation, service token or provider key as needed. Preserve the dedicated database and quota row.


## Verified deployment preparation (2026-12-23)

- Debian Trixie, Python 3.12.16 and pinned Node.js base image.
- pip and ensurepip removed from the final runtime filesystem.
- Local security probe passed, including invitation lockout regression.
- Dedicated Neon PostgreSQL 18.7 database provisioned.
- TLS certificate and hostname verification passed.
- Restricted reader permissions and exact synthetic corpus verified.
- Python database validation and live quota reservation passed.
- Hosted performance, live provider streaming and cancellation remain unverified.


## Residual vulnerability assessment (2026-12-23)

Local tested image ID: `sha256:b4489d8aa33557116a1acb29cf8e5897505dcc0042c5b326a3cd5bc88c3736dc`.

Docker Scout reported two critical and one high severity
findings associated with the Debian Perl source package.

| Advisory | Affected component | Assessment |
|---|---|---|
| CVE-2026-151128 | Module::Load | Vulnerable module absent |
| CVE-2026-151129 | Module::Load | Vulnerable module absent |
| CVE-2026-148636 | CPAN::Meta::YAML | Vulnerable module absent |

The affected modules were not found in the inspected runtime.
These findings are assessed as not applicable to that runtime
because the vulnerable components are absent. The essential
perl-base package remains installed.

References:
- https://openwall.com/lists/oss-security/2026/12/14/16
- https://openwall.com/lists/oss-security/2026/12/09/15

This is not a zero-vulnerability claim. Medium and low severity
OS findings remain. Reassess on every image or dependency update.
The actual hosted image must also be verified before sharing invites.


## Final runtime exposure review (2026-12-24)

Docker Scout local image inventory:
- 35 findings across 13 packages.
- 2 critical, 1 high, 5 medium, 27 low.
- Critical/high module-absence assessment remains unchanged.

Four medium Perl findings affect File::Path:
CVE-2026-139841, CVE-2026-139842,
CVE-2026-139843 and CVE-2026-139845.

File::Path 2.18 is installed.
GNU tar also has medium finding CVE-2025-45582.
Scout reported no fixed versions for these findings.

Source inspection found no matching direct shell execution
or archive extraction operations in the searched application
paths. The demo accepts bounded text questions, not archives
or filesystem paths.

The runtime uses non-root UID/GID 65534.
Direct exposure appears limited, but the findings remain
unpatched and indirect dependency exposure is not excluded.

The current Debian Trixie runtime is retained.
Do not interpret this assessment as vulnerability-free.
Low severity findings require further review.
The exact hosted image has not been independently scanned.


## Hosted validation results (2026-12-24)

Deployment: https://eih-portfolio.onrender.com/demo
Application deployment commit: 56eac31
Hosting: Render Free, Neon Free and Groq Free.

Verified controls and functionality:
- Hosted HTTPS application startup.
- Public health endpoint returned HTTP 204.
- Unauthenticated demo and chat requests returned HTTP 401.
- Authenticated prohibited backend routes returned HTTP 404.
- External TCP connection to port 8000 failed.
- FastAPI bound exclusively to 127.0.0.1:8000.
- Cross-origin rejection reported successful.
- Old invitation password rejected after credential rotation.
- New invitation password accepted.
- Live retrieval and answer generation succeeded.
- Insufficient-evidence handling succeeded on a test question.
- Hosted rate-limit rejection returned HTTP 429.
- Browser received SSE events.
- Database budget row contained 12 daily reservations
  after the password redeployment.
- No unexpected crashes visible in inspected hosting logs.

Residual limitations:
- Exact hosted image not independently scanned.
- Local image has 35 reported vulnerability findings.
- All 27 low-severity findings inventoried across 13 packages.
- Individual low-severity exploitability reviews remain open.
- Scout reported no fixed versions for the residual findings.
- Hosted CPU and memory metrics unavailable on the free plan.
- Incremental token delivery not conclusively verified.
- End-to-end cancellation remains inconclusive.
- Daily quota exhaustion boundary not tested.

Retain invitation-only access, monitor supported security
updates and reassess before expanding access.
Target hosting cost: zero, subject to provider free-tier limits.
This deployment is not claimed to be vulnerability-free.
