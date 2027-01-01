# AI Competency Assessment

.NET 8 API, Angular 17 UI, and Python services for assessing AI competency. Phase 0 establishes the working development baseline; Phase 1 adds the thesis-aligned competency taxonomy and CV rubric; Phase 2 adds the parallel test branch: reviewed questions, blueprint-built standard forms, seven-group scores and levels, and CTT item analysis. Phase 3 adds consent-gated CV intake: a cv-analyzer service extracts, normalizes, sections and de-identifies PDF/DOCX CVs, with identifying data kept in a separate PII vault. Phase 8 analyses the de-identified text: a queue runs a versioned model bundle and candidates see a seven-group profile with its evidence. Phase 9 compares the CV and test profiles group by group, without an overall score. Phase 10 adds the fairness and robustness analyses, a usability survey and `make thesis-tables`. IRT/CAT/BKT are experimental extensions behind `Features:AdaptiveTesting` (off by default).

## Start the development stack

Install Docker with Docker Compose v2, then run from the repository root:

```bash
./scripts/dev-up.sh
```

The script copies `infra/.env.example` to `infra/.env` if needed and builds/starts PostgreSQL, the API, frontend, ML service, CV analyzer, question generator, MongoDB, RabbitMQ, MinIO, and Qdrant. MinIO builds a pinned community release from source. The compose project is named `ai-cas-dev`; its volumes are separate from the old default `infra` project.

- UI: http://localhost:4200
- API / Swagger: http://localhost:5080/swagger
- ML service: http://localhost:8001/docs
- CV analyzer: http://localhost:8002/docs
- Question generator: http://localhost:8000/docs
- PostgreSQL: localhost:5434

Development admin: `admin@example.com` / `Password123!`. Candidates can register at `/candidate/register`. The seed admin credentials and development signing certificates are for this local stack.

Question generation requires a provider key in `infra/.env` and provider/model settings in `src/question-generator/configs/model.yaml`. Startup and automated acceptance checks make no paid LLM calls.

## Test branch workflow

1. Create or generate questions (they start as drafts), review them from `/admin/questions`, then publish them. Only reviewed, published objective questions (`mcq_single`, `mcq_multi`, `true_false`) can be used in test forms; `/admin/questions/coverage` shows gaps per group and level.
2. Build a form at `/admin/tests/new`: set per-group quotas, an optional level mix and a seed, preview it, then save and publish. A **standard** form needs 5–6 items per group and 35–42 in total; candidates start it with “Start standard test”. Published forms are frozen.
3. Group levels use the approved rule `tl-v1`: below 50% Basic, 50–79.99% Intermediate, 80% or more Advanced, and at least five items per group. Published rules are immutable; create and approve a new version at `/admin/tests/level-mapping` to change it.
4. Read CTT results at `/admin/tests/{id}/analysis` and export the items, reliability and response-matrix CSV files.

Set `Features__AdaptiveTesting=true` on the API to re-enable the experimental adaptive test and IRT/BKT profile.

## CV intake workflow

1. Complete and approve the consent form at `/admin/cv` → Consent forms. The repository ships only the seeded `consent-v1-draft` ([Appendix C draft](docs/appendix-c-draft.md)), whose bracketed placeholders block publication until they are filled in. Publishing records the approver. Candidates cannot upload until a form is active, so each deployment that collects CVs publishes its own.
2. Candidates open **My CV** (`/candidate/cv`), confirm every consent statement, and upload a PDF or DOCX (at most 10 MB). The original goes to the private MinIO bucket `cv-raw`. The cv-analyzer extracts the text (OCR for scanned pages), removes identifying details and splits the text into sections. Candidates can view the de-identified result, delete a CV, or withdraw consent, which deletes all their CVs.
3. When a model bundle is active, each processed CV is analysed automatically and **Competency profile** opens the result. See [CV analysis](#cv-analysis).
4. Staff read de-identified CVs, quality flags and the audit log at `/admin/cv`, after stating a purpose; every read is logged. Originals, replaced values and the account behind a pseudonym are never shown.
5. Originals and replaced values are deleted 24 months after upload. CVs whose quality flags refuse automatic inference are marked *Needs review*.

Stop the stack while preserving its data:

```bash
docker compose -f infra/docker-compose.yml down
```

Changing the public API/UI ports also requires matching the OIDC authority/redirect settings in `frontend/ai-competency-ui/src/environments/environment.ts` and backend client/CORS configuration.

## Existing databases

The API applies EF migrations at startup. An older database created with `EnsureCreated` or the former hand-written schema needs reconciliation before reuse. Do not apply the initial migration over existing tables. The new compose project provides an isolated fresh baseline; it does not migrate or delete the old project's data.

Read [Phase 0 database transition notes](docs/phase-0-progress.md) before pointing the API at an existing database. Historical fallback user IDs remain in a `legacy:` namespace; custom skill mappings stop the catalogue migration for review. No existing application database was modified during development verification.

## Run services from source

Use .NET 8 or a compatible newer SDK, Node.js 22, and Python 3.12. Start the supporting containers, then:

```bash
dotnet restore ai-competency-assessment.sln
dotnet tool restore
dotnet run --project backend/AiCompetency.Api --urls http://localhost:5080
```

In a second terminal:

```bash
cd frontend/ai-competency-ui
npm ci
npm start
```

`ng serve` proxies `/api` to port 5000. The auth interceptor adds tokens to protected API requests; components do not set their own bearer headers. OIDC authorization/token/logout requests go to the configured authority on port 5000.

To run ML locally:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cd src/ml_service
../../.venv/bin/uvicorn main:app --host 127.0.0.1 --port 8001
```

To run the CV analyzer locally, install Tesseract with Vietnamese data (for example, `apt-get install tesseract-ocr tesseract-ocr-vie`, or point `TESSDATA_PREFIX` at a folder with `vie.traineddata`), then:

```bash
cd src
../.venv/bin/uvicorn cv_analyzer.app.main:app --host 127.0.0.1 --port 8002
```

The API reads `Cv:AnalyzerUrl` and `Cv:Storage:*` (MinIO endpoint, keys, bucket) from configuration.

If a compose service already publishes a port, stop that service before starting its source equivalent.

## CV analysis

Analysis needs a model bundle in the MinIO bucket `cv-models`. Bundles are built from research runs and are not in the repository. Publish one from its directory with the MinIO address and credentials in the environment:

```bash
CV_MODELS_ENDPOINT=localhost:9000 CV_MODELS_ACCESS_KEY=minio CV_MODELS_SECRET_KEY=minio123 PYTHONPATH=src \
  .venv/bin/python -m cv_analyzer.serving.publish data/cv-private/bundles/cv-bundle-v1.3
```

Then open **CV analysis → Model registry** (`/admin/predictions`), choose **Look for new versions** and activate the version. Activating an earlier version rolls back. Published versions cannot be overwritten.

In `cv-bundle-v1.3`, the Branch E models decide the levels and link the evidence to behavior indicators. If they cannot run, the Tier 0 rules answer. The bundle uses no LLM, so no CV text leaves the system. Give cv-analyzer about 5 GB of memory for it. The profile records which tier was used.

The primary model of the bundles up to `cv-bundle-v1.2` is an LLM (Tier 3). It is used when `CV_TIER3_API_KEY` is set in `infra/.env` and, for participants' CVs, when PII recall has been verified for the preprocessing version (`/admin/annotation`). Otherwise the local Tier 1 model answers, and Tier 0 rules if that fails.

## Usability survey

Participants with an analysed CV or a completed test can answer the ten SUS statements at `/candidate/usability`, and change or delete their answers. Staff see scores and comments without accounts at `/admin/usability` and can export the answers as CSV.

## Thesis tables

```bash
make thesis-tables
```

This rebuilds the result tables of thesis Chapter 3 and Appendix I in `data/cv-private/thesis-tables` from the recorded runs named in `src/cv_analyzer/research/configs/thesis-tables-cvds-v2.yaml`. It trains nothing and calls no model. It computes the metrics again from the stored predictions, and stops if a metric or a table differs from the record. `index.md` lists the run and commit behind each table, and the tables that have no data yet. The runs and the dataset contain CV text and are not in the repository, so the command needs a machine that has them.

The [Phase 10 notes](docs/phase-10-progress.md) describe the fairness and robustness runs.

## Checks

```bash
dotnet test ai-competency-assessment.sln
cd frontend/ai-competency-ui
npm run lint
npm test
npm run build
cd ../..
.venv/bin/ruff check src/ml_service src/question-generator src/cv_analyzer scripts/smoke-stack.py scripts/smoke-bundle.py
.venv/bin/pytest -q
PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.synthetic --out /tmp/cv-synthetic --count 50
PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.evaluate /tmp/cv-synthetic --min-recall 0.98
./scripts/verify-schema.sh
./scripts/verify-stack.sh
```

Backend integration tests use Testcontainers (PostgreSQL and RabbitMQ) and require Docker. To run only unit tests, add `--filter 'Category!=Integration'` to `dotnet test`. Schema checks and compose acceptance use disposable databases/projects and remove their own containers/volumes afterward. The compose validation script uses random localhost ports and the Compose `!override`/`!reset` features; Compose before 2.24 ignores `!override`, so stop other stacks that publish the default API/UI/ML/PostgreSQL ports when validating with an older release.

`verify-stack.sh` reviews and publishes 35 synthetic questions, publishes a standard form, registers two synthetic candidates with real access tokens, checks admin 403 responses, hidden adaptive endpoints and isolated histories, submits both tests, and checks seven-group levels from the approved rule, CTT computed by the real ML service, and reports. For Phase 3 it publishes a test consent form and uploads a Vietnamese DOCX and a text PDF through the real cv-analyzer and MinIO. It then checks the de-identified results, and that the CVs' identifying values appear only in the `vault` schema and the `cv-raw` bucket, not in analysis tables or service logs. For Phase 8 it publishes a small synthetic model bundle, activates it, and checks the queued analysis and its Tier 1 fallback. For Phase 9 the participant with the CVs takes the standard test, and it checks the comparison of both profiles and the staff figures. For Phase 10 that participant answers the usability survey. It also verifies service health, frontend SPA routing, and the API proxy. External LLM generation and the full browser SSO redirect flow are outside this smoke test.

The Docker API build defaults to SDK 8 / runtime 8. For a machine with an already cached compatible build SDK, validation accepts an override:

```bash
VALIDATION_SDK_IMAGE=mcr.microsoft.com/dotnet/sdk:10.0-noble ./scripts/verify-stack.sh
```

For disposable validation on a machine with limited Docker disk capacity, reuse the images built for this checkout and place validation data in temporary memory mounts:

```bash
VALIDATION_REUSE_IMAGES=1 VALIDATION_TMPFS=1 ./scripts/verify-stack.sh
```

This does not change the persistent volumes in the development compose configuration.

GitHub Actions runs backend/Testcontainers, frontend lint/tests/production build, Python lint/tests for both services, schema verification, and compose acceptance. All four jobs passed in the [Phase 0 acceptance run](https://github.com/vulang/ai-competency-assessment/actions/runs/38152153743), including a fresh SDK 8/runtime 8 build and persistent-volume Compose startup, and again in the [Phase 1 acceptance run](https://github.com/vulang/ai-competency-assessment/actions/runs/41474221369).

## Design and research documents

- [Architecture](docs/architecture.md)
- [Thesis roadmap](docs/roadmap.md)
- [Phase 0 implementation and verification](docs/phase-0-progress.md)
- [Phase 1 completion and verification](docs/phase-1-progress.md)
- [Phase 2 test branch, CTT method and verification](docs/phase-2-progress.md)
- [Phase 3 CV intake, preprocessing, de-identification and verification](docs/phase-3-progress.md)
- [Phase 4 annotation, dataset tooling and verification](docs/phase-4-progress.md)
- [Phase 8 CV analysis service, UI and verification](docs/phase-8-progress.md)
- [Phase 9 comparison of CV and test profiles](docs/phase-9-progress.md)
- [Phase 10 fairness, robustness, usability and thesis tables](docs/phase-10-progress.md)
- [CV dataset datasheet](docs/cv-datasheet.md)
- [CV annotation guide](docs/annotation-guide.md)
- [Approved Appendices A/B](docs/appendix-a-b-v1.md)
- [Appendix C draft: consent form and de-identification](docs/appendix-c-draft.md) and the [completed form `consent-v1`](docs/appendix-c-v1.md)
- [Methods: CV analysis, CTT and the IRT/CAT/BKT extension](docs/ml-methods.md)
- [Generated PostgreSQL migration script](db/schema.sql) and [PII vault script](db/vault-schema.sql)

The `p0-v1` catalogue is a compatibility seed for existing assessment skill mappings. Phase 1 adds structured question group/level fields and active `cv-v1` with 63 bilingual behavior indicators and four-level CV rubric rules. The project owner confirmed expert review and approval on 2026-10-12; the earlier draft remains inactive. Admins can edit copied drafts at `/admin/framework` and publish later versions. Existing published questions with unmapped legacy labels stop migration for reconciliation. `db/schema.sql` is generated with `dotnet ef migrations script --idempotent --context ApplicationDbContext` and `db/vault-schema.sql` with `--context VaultDbContext`; EF migrations are the schema source of truth.
