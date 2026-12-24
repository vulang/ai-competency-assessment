AI Competency Assessment Architecture
=====================================

This document captures a textual version of the provided architecture diagram so it can
be reviewed alongside the implementation.

Frontend (Angular)
------------------
- Candidate web app and admin portal.
- HTTPS + WSS (SignalR) for realtime chat/monitoring.
- Auth tokens issued by the identity service, validated at the API gateway.

API Gateway + Security
----------------------
- TLS termination, routing, and auth token validation.
- Optional rate limits and request logging.

Backend Services (.NET / Minimal APIs)
--------------------------------------
- Identity service: user management, roles, token issuance.
- Competency core service: frameworks, domains, skills, criteria.
- Content management service: question bank and attachments.
- Reporting & analytics service: exam outcomes, score distribution.
- Exam sandbox service: orchestrates sandbox runs, collects logs, and pushes
  events for grading.

AI Grading Engine
-----------------
- LLM-as-a-judge logic orchestrated by Semantic Kernel functions.
- Receives candidate answers (and sandbox logs when applicable).
- Emits structured grading results and feedback.

Sandbox Isolation
-----------------
- Executes candidate code in containerized sandboxes.
- Streams stdout/stderr and runtime metrics to the backend.

AI Integration Service
----------------------
- Central integration layer for model routing and prompt orchestration.
- Talks to external LLM APIs (OpenAI, Gemini, Claude) or internal models.

Async Messaging
--------------
- Message queue for grading jobs and long-running tasks.

Data Layer
----------
- Primary relational store (PostgreSQL) for structured entities.
- Interaction store (MongoDB) for chat and session traces.
- Vector store (pgvector/Qdrant/Pinecone) for semantic retrieval.
- Object storage (S3/MinIO/Azure Blob) for submissions and artifacts.

CV Branch (Phase 3)
-------------------
- cv-analyzer (Python, stateless): extracts PDF/DOCX text with OCR fallback, normalizes it,
  replaces PII with type tokens, splits sections and sets quality flags (`pp-v1`).
- The API stores originals in the private MinIO bucket `cv-raw`, identifying data (account ↔
  pseudonym, consent, file records, replaced values, append-only audit log) in the PostgreSQL
  `vault` schema, and de-identified text in `cv_documents` under a pseudonym.
- Pending rows in `cv_documents` are the processing queue; a hosted worker calls cv-analyzer and
  another applies the 24-month retention period. See docs/phase-3-progress.md.

CV Analysis (Phase 8)
---------------------
- `POST /analyze` in cv-analyzer runs a versioned model bundle from the MinIO bucket `cv-models`:
  Tier 3 (LLM) → Tier 1 (logistic regression) → Tier 0 (rules), with abstention per group. A bundle with
  Branch E models (XLM-R and BGE-M3 on the CPU) links the evidence to behavior indicators.
- The API is the only writer of `cv_predictions`. It publishes prediction IDs, never CV text, to the
  RabbitMQ queue `cv-analysis`; a hosted worker consumes them and calls cv-analyzer. A sweep republishes
  rows without a message and retries failures.
- `cv_model_bundles` is the registry: one active version, and the SHA-256 of each manifest, which
  cv-analyzer checks before loading. See docs/phase-8-progress.md.

CV and Test Comparison (Phase 9)
--------------------------------
- The API pairs a participant's current CV profile with their latest standard form and compares the two
  levels per group under rule `int-v1`: four states and a recommendation, with no overall score.
- `vault.integration_reports` stores the comparison. It is in the vault because it joins a pseudonym's CV
  to a test session, which belongs to an account. See docs/phase-9-progress.md.

Key Flows
---------
- Candidate starts exam -> session created -> answers stored -> grading job queued.
- Sandbox questions run in containers -> logs stored -> grading engine uses logs.
- Admin manages frameworks, domains, skills, questions, and exam composition.
- Candidate consents -> uploads a CV -> original stored in the vault bucket -> cv-analyzer
  de-identifies it -> PII to the vault schema, de-identified text to the analysis schema
  -> analysis queued -> seven-group profile with evidence and suggestions.
- Candidate has a CV profile and a completed standard form -> both profiles side by side with advice.
