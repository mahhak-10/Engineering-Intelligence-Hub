# Engineering Intelligence Hub

**A retrieval-augmented AI platform for engineering knowledge discovery, incident analysis, and evidence-grounded question answering.**

![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-000000?style=for-the-badge&logo=nextdotjs&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white)

[**Live Demo**](https://eih-portfolio.onrender.com/demo) · [**Research Release**](https://github.com/mahhak-10/Engineering-Intelligence-Hub/tree/v0.1.0-research) · [**Deployment Documentation**](https://github.com/mahhak-10/Engineering-Intelligence-Hub/blob/codex/deployment-prep/deploy/demo/README.md)

> The hosted demo is invitation-protected. Access is available upon request. Free-tier cold starts may affect initial response times.

---

## Overview

Engineering teams generate substantial amounts of technical knowledge through incident reports, documentation, architectural decisions, and operational procedures.

Finding reliable information across these sources is often time-consuming, while conventional LLM applications can generate unsupported answers without sufficient context.

Engineering Intelligence Hub addresses this problem through Retrieval-Augmented Generation (RAG), combining semantic retrieval, local embedding inference, evidence-aware generation, and systematic retrieval evaluation.

The project includes a research application for retrieval experimentation and a separately hardened, cloud-hosted portfolio demonstration.

## Project Highlights

| Metric | Result |
|---|---:|
| Research evaluation runs | 28 |
| Question evaluations | 1,260 |
| Research corpus documents | 44 |
| Baseline document chunks | 641 |
| Best measured retrieval Hit@5 | 87.88% |
| Hit@5 improvement | +12.12 percentage points |
| Reported container vulnerability reduction | 73.9% |
| Local container peak memory | 312.9 MiB |
| Target hosting expenditure | $0/month |

## Key Features

- Semantic retrieval using dense vector embeddings.
- Evidence-grounded AI question answering.
- Source references alongside generated responses.
- Insufficient-evidence handling for unsupported questions.
- Local ONNX-based embedding inference.
- PostgreSQL and pgvector retrieval in the research application.
- Server-Sent Events (SSE) response delivery.
- Systematic retrieval benchmarking.
- Docker-based application deployment.
- Invitation-protected hosted demonstration.
- Database-backed generation quotas.

## System Architecture

### Research Application

```mermaid
flowchart TD
    A[Engineering Documents] --> B[Document Processing and Chunking]
    B --> C[BGE Embedding Model]
    C --> D[(PostgreSQL / pgvector)]

    E[User Question] --> F[Next.js Frontend]
    F --> G[FastAPI]
    G --> H[Query Embedding]
    H --> D
    D --> I[Relevant Context]
    I --> J[LLM Generation]
    J --> K[Evidence and Citation Handling]
    K --> F
```

### Hosted Portfolio Deployment

```mermaid
flowchart TD
    U[Invited Visitor] -->|HTTPS| N

    subgraph Render["Render Docker Container"]
        N["Next.js - Public HTTPS Entry Point"]
        P["Authentication and Request Validation"]
        F["FastAPI - 127.0.0.1:8000"]
        E["Local ONNX Embeddings"]
        R["In-Memory Vector Retrieval"]

        N --> P
        P -->|Internal Service Token| F
        F --> E
        E --> R
    end

    F -->|Verified TLS| DB[(Neon PostgreSQL)]
    DB -->|Synthetic Passages and Quota State| F
    R --> L[Groq LLM API]
    L --> F
    F -->|SSE| N
```

The hosted demonstration intentionally exposes only the Next.js frontend.

FastAPI binds exclusively to the container's loopback interface. Requests pass through a fixed server-side route with authentication, Origin validation, request limits, and an independent internal service token.

The hosted demo uses three fictional engineering passages and in-memory vector retrieval rather than exposing the full research corpus.

## Technology Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js, React, TypeScript |
| Backend | Python, FastAPI |
| Database | PostgreSQL, pgvector |
| Cloud Database | Neon PostgreSQL |
| Embedding Model | BGE Small English v1.5 |
| Embedding Runtime | ONNX Runtime, NumPy |
| LLM Provider | Groq |
| Generation Model | GPT-OSS 20B |
| API Streaming | Server-Sent Events |
| Containerization | Docker |
| Cloud Hosting | Render |
| Security Scanning | Docker Scout |
| Version Control | Git, GitHub |

## Retrieval Research and Evaluation

A central objective of this project was to improve retrieval quality through controlled experimentation rather than relying exclusively on qualitative LLM responses.

The evaluation suite includes:

- 45 benchmark questions per run.
- 33 answerable and 12 unanswerable questions.
- 28 completed evaluation runs.
- 1,260 total question evaluations.
- An isolated evaluation environment.
- Reproducible retrieval configuration comparisons.

### Benchmark Results

| Retrieval configuration | Hit@5 |
|---|---:|
| Original baseline | 75.76% |
| Best read-only retrieval probe | 84.85% |
| Best evaluated chunking configuration | **87.88%** |

The best evaluated configuration used:

- 500-token chunks.
- 50-token overlap.
- Document header inclusion.
- Top-5 vector retrieval.
- A maximum of one retrieved result per source.

This configuration improved Hit@5 by **12.12 percentage points** over the original baseline and exceeded the 80% retrieval target.

### Research Findings

- Chunking strategies materially influence retrieval effectiveness.
- Source-level result limits can improve retrieval diversity.
- Increasing retrieval depth does not necessarily improve complete multi-source coverage.
- Retrieval accuracy and generated answer correctness require separate evaluation.

Complete multi-source retrieval remained a limitation.

The reported benchmark results measure retrieval performance, not end-to-end LLM answer accuracy. Comprehensive answer correctness, citation faithfulness, and generation latency targets were not established by these experiments.

[Read the detailed research evaluation report](evaluation/summaries/isolated_retrieval_release.md)

## Security Engineering

The hosted application was designed around restricted access, least privilege, bounded resource consumption, and reduced public attack surface.

### Application Security

- HTTPS invitation authentication.
- Timing-safe credential comparison.
- Independent internal backend authentication.
- Exact-Origin validation.
- Server-side authorization enforcement.
- Restricted public route allowlist.
- Request body and question-length limits.
- Bounded provider response generation.
- No public document upload or general database endpoints.

### Infrastructure Security

- FastAPI bound exclusively to loopback.
- Non-root container execution.
- Digest-pinned Docker base images.
- Restricted Docker build context.
- Runtime removal of Python package installation tooling.
- TLS certificate and hostname verification for PostgreSQL.
- Separate database reader and object-owner roles.
- Restricted database permissions.
- Server-side handling of provider credentials.

### Resource Protection

The hosted application uses a persistent PostgreSQL quota mechanism.

| Resource | Configured limit |
|---|---:|
| Concurrent chat requests | 1 |
| Requests per calendar minute | 3 |
| Daily generation reservations | 30 |
| Maximum request body | 4 KiB |
| Maximum question length | 600 characters |
| Maximum provider attempts per reservation | 1 |
| Maximum completion tokens | 512 |
| Provider stream deadline | 30 seconds |

Failed generation attempts also consume reserved quota.

### Security Validation

| Test | Observed result |
|---|---|
| Public health endpoint | HTTP 204 |
| Unauthenticated application access | HTTP 401 |
| Unauthenticated chat API | HTTP 401 |
| Authenticated restricted backend routes | HTTP 404 |
| External TCP access to backend port | Unreachable |
| Previous password after rotation | HTTP 401 |
| New password after rotation | HTTP 200 |
| Hosted rate-limit rejection | HTTP 429 |
| Live retrieval and generation | Successful |
| Unsupported-question abstention | Successful on tested question |
| SSE event delivery | Observed |

These results establish the tested security boundaries. They do not constitute a comprehensive penetration test or a guarantee against all vulnerabilities.

## Container Optimization and Hardening

The deployment image was reviewed and hardened through base-image selection, dependency remediation, runtime package reduction, and vulnerability scanning.

| Metric | Original image | Hardened image |
|---|---:|---:|
| Reported vulnerability findings | 134 | 35 |

**Reduction in reported findings: 73.9%.**

The hardened image was also tested under a constrained local environment.

| Resource | Local test result |
|---|---:|
| Memory limit | 512 MiB |
| Startup peak | 278.2 MiB |
| Workload peak | 312.9 MiB |

Residual vulnerabilities remain. Critical and high findings received a module-level applicability assessment, while installed medium-severity components and other residual findings remain subject to security review.

The exact hosted image has not been independently scanned.

[Read the deployment and residual security assessment](https://github.com/mahhak-10/Engineering-Intelligence-Hub/blob/codex/deployment-prep/deploy/demo/README.md)

## Live Demonstration

The invitation-only hosted application demonstrates:

- Engineering knowledge retrieval.
- Source-grounded answers.
- Explicit insufficient-evidence responses.
- Restricted frontend-to-backend communication.
- Persistent generation quotas.

Example questions:

```text
What is the Beacon worker's retry policy?

What is the maintenance policy?

What is the receipt retention policy?

Who founded Beacon, and what was its annual revenue in 2025?
```

The final question demonstrates how the application handles information that is not supported by the available corpus.

**Live application:** https://eih-portfolio.onrender.com/demo

Invitation credentials are available privately upon request.

## Repository Organization

```text
Engineering-Intelligence-Hub/
├── backend/          # FastAPI, retrieval and generation
├── frontend/         # Next.js and TypeScript interface
├── evaluation/       # Benchmarking and research reports
├── scripts/          # Corpus and evaluation utilities
└── tests/            # Application tests
```

The `codex/deployment-prep` branch additionally contains:

```text
deploy/demo/
├── Dockerfile
├── Dockerfile.dockerignore
├── README.md
├── assets.py
├── bootstrap.sql
├── measure.py
├── passages.csv
├── render.yaml
├── requirements-linux.txt
└── start.sh
```

## Running the Hosted Demo Locally

Clone the repository and select the deployment branch:

```bash
git clone https://github.com/mahhak-10/Engineering-Intelligence-Hub.git

cd Engineering-Intelligence-Hub

git checkout codex/deployment-prep
```

Build the Docker image:

```bash
docker build --platform linux/amd64 --provenance=mode=max --sbom=true -f deploy/demo/Dockerfile -t eih-portfolio:prep-local .
```

The deployment requires a dedicated PostgreSQL database, approved corpus, restricted reader credentials, invitation credentials, and a configured LLM provider.

Follow the [deployment runbook](https://github.com/mahhak-10/Engineering-Intelligence-Hub/blob/codex/deployment-prep/deploy/demo/README.md) for database provisioning, environment variables, and container validation.

Never commit passwords, API keys, connection strings, or environment files containing credentials.

## Deployment

| Service | Purpose |
|---|---|
| Render | Docker-hosted application |
| Neon | Dedicated PostgreSQL database |
| Groq | LLM generation |
| GitHub | Source control and research documentation |

The portfolio deployment targets a monthly infrastructure cost of **$0**, subject to provider free-tier usage limits.

The public demonstration is deliberately smaller than the research application to limit resource consumption and data exposure.

## Known Limitations and Future Improvements

- Improve complete multi-source retrieval coverage.
- Expand answer correctness and citation-faithfulness evaluation.
- Independently scan the exact hosted image.
- Continue residual vulnerability review.
- Establish end-to-end cancellation behavior.
- Verify incremental token delivery more thoroughly.
- Improve insufficient-evidence and rate-limit UI messages.
- Expand observability when suitable infrastructure is available.

## What This Project Demonstrates

Engineering Intelligence Hub brings together:

- Full-stack software engineering.
- Retrieval-Augmented Generation.
- Information retrieval experimentation.
- AI model integration.
- Database design and least-privilege authorization.
- API security.
- Container hardening.
- Cloud infrastructure.
- Performance and resource optimization.
- Reproducible technical evaluation.
- Responsible documentation of engineering limitations.

The project emphasizes building, measuring, securing, and deploying an AI system rather than simply integrating an LLM API.

---

## Author

**Mahak Jain**

[GitHub Profile](https://github.com/mahhak-10)

*Built as an engineering research and portfolio project focused on reliable AI-powered knowledge retrieval, secure application architecture, and measurable system improvements.*
