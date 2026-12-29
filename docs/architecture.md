# Architecture

The system has two branches that never merge into one score: CV analysis (the main method of the thesis) and a parallel
standard test. The methods are described in [ml-methods.md](ml-methods.md).

## Components

| Component | Technology | Role |
|---|---|---|
| Web app | Angular 17 | Candidate pages (`/candidate`) and staff pages (`/admin`) |
| API | .NET 8, EF Core, OpenIddict | Accounts and tokens, all business rules, the only writer of the database |
| cv-analyzer | Python, FastAPI | Text extraction and de-identification (`pp-v1`), CV analysis with a model bundle; keeps no data |
| ml-service | Python, FastAPI | CTT item analysis; IRT and BKT for the adaptive extension |
| question-generator | Python, FastAPI | Drafts questions with an LLM; people review and publish them |
| PostgreSQL | schemas `public` and `vault` | Structured data; `vault` holds everything that links a CV to a person |
| MinIO | buckets `cv-raw` and `cv-models` | Original CV files, model bundles |
| RabbitMQ | queue `cv-analysis` | CV analysis jobs |

The Compose stack also starts MongoDB and Qdrant. The running services do not use them; the research code of Branch E can use
Qdrant as an indicator index.

The browser reaches the API through the web server's `/api` proxy and signs in with OIDC. The API validates its own tokens and
checks roles on every staff endpoint. The Python services are called only by the API.

## CV branch

```
upload → cv-raw (original) → cv-analyzer: extract, de-identify, split into sections
           ├─ replaced values, account ↔ pseudonym, consent, audit log → schema vault
           └─ de-identified text under a pseudonym → cv_documents
cv_documents → queue cv-analysis (prediction id only) → cv-analyzer: bundle → cv_predictions → profile
```

- **Intake.** A CV needs active consent. Pending rows in `cv_documents` are the processing queue, and a hosted worker calls
  cv-analyzer. Another worker deletes originals and replaced values after 24 months. See
  [phase-3-progress.md](phase-3-progress.md).
- **Analysis.** A versioned bundle holds the models, thresholds and hashes. The tiers are tried in the order the bundle gives.
  In `cv-bundle-v1.3`, Branch E decides the levels and links the evidence to behavior indicators, and Tier 0 (rules) is the
  fallback; no LLM is used. In the bundles up to `cv-bundle-v1.2` the order is Tier 3 (LLM), Tier 1 (logistic regression),
  Tier 0. A group without enough confidence or evidence is marked for review instead of getting a level.
- **Registry.** `cv_model_bundles` has one active version and the SHA-256 of each manifest, which cv-analyzer checks before
  loading. Activating an earlier version rolls back. A sweep republishes jobs without a message and retries failures. See
  [phase-8-progress.md](phase-8-progress.md).

## Test branch

- Questions go from draft to reviewed to published. A blueprint and a seed build a form; publishing freezes it.
- Submission stores a score and a level per group (`tl-v1`). ml-service computes the CTT statistics from the stored
  responses. See [phase-2-progress.md](phase-2-progress.md).
- The adaptive test and the IRT/BKT profile are an extension behind `Features:AdaptiveTesting`, off by default.

## Comparison and evaluation

- **Comparison.** Rule `int-v1` compares the CV and test levels per group. The reports are in the vault, because they join a
  pseudonym's CV to a test session of an account. See [phase-9-progress.md](phase-9-progress.md).
- **Usability.** `usability_responses` holds one SUS answer per account. Staff see scores and comments without accounts.
- **Operations.** `/admin/predictions` shows p50/p95 times, unreadable CVs, the share of analyses per tier, fallbacks and LLM
  cost.
- **Research.** The code in `src/cv_analyzer/research` trains and evaluates the models outside the services and writes each run
  to `data/cv-private/runs`. `make thesis-tables` rebuilds the thesis tables from those runs. See
  [phase-10-progress.md](phase-10-progress.md).

## Privacy boundaries

- Tables outside `vault` and the service logs contain no identifying values of a CV. `scripts/verify-stack.sh` checks this.
- An LLM receives only de-identified text, only when PII recall has been verified for the preprocessing version, and never a
  text in which an identifier is still detected.
- Staff read CVs under a pseudonym after stating a purpose, and every read is logged.
