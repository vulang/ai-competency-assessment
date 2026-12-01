# Phase 4 — Annotation, evidence spans and the CV dataset

Status: **tooling complete on 2026-12-01; the dataset itself is not built yet.** Every step from real CV to locked test set now has working, tested code. The steps that need real data or people have not happened yet:

- collecting source-A CVs;
- measuring PII recall on at least 30 hand-labelled real CVs (deferred from Phase 3);
- running the LLM annotators;
- adjudication and test-set review;
- reaching N ≥ 150 annotated real CVs.

The completion criteria (N ≥ 150, an IAA report, a locked manifest, a leak check in CI) are therefore **not met**; see [Still to do](#still-to-do).

## Decisions

- **Two LLM annotators, with a person adjudicating** (roadmap §8.2 item 1, decided by the project owner on 2026-12-01). This replaces both Label Studio and the thesis's two human annotators. Two independently configured LLMs label every CV; a person decides the groups they disagree on, and confirms every group of every test-set CV. Consequences for the thesis:
  - **RQ1 measures model–model agreement.** QWK, α and the level-0 agreement in Table 3.2 compare LLM A with LLM B, not two people. The report says so, and Chapter 3 should too.
  - **Tier 3 bias.** Gold labels that come from LLMs favour the LLM classifier of Phase 6. Requiring human review of the whole test set limits this. Report how often the reviewer changed an agreed LLM label (reason `correction` or a changed level under `test_review`).
  - **Independence.** The two annotators must differ in model or prompt. cv-analyzer refuses to start with two identical profiles. By default A uses `rubric-v1` (group by group against the rubric) and B uses `evidence-v1` (collect passages first, then map them). Two different models are better than two prompts on one model.
- **Configurable endpoint.** Any OpenAI-compatible endpoint, such as OpenAI or self-hosted vLLM/gpt-oss, through `CV_LLM_*` or `CV_ANNOTATOR_{A,B}_*`. Every annotation records the model, prompt version, temperature, seed, endpoint host, and a hash of the reply. Sending real CVs to a commercial API must be covered by the published consent form; the audit log records the endpoint host for every call.
- **Resolving the two labels** (thesis §2.4.2, `CvAnnotationRules`):

  | Annotators | Result |
  | --- | --- |
  | Same level | kept (`agreed`) |
  | Adjacent non-zero levels | the lower one (`lower_of_adjacent`) |
  | Levels two or more apart | adjudication (`level_gap`) |
  | 0 vs evidence | adjudication (`evidence_disagreement`) |
  | Level 1–3 with no located span | adjudication (`missing_span`, thesis §2.3) |
  | Missing group or invalid level | adjudication (`invalid_label`) |

  The thesis does not say what to do with adjacent levels. Taking the lower one never claims more than both annotators found, which matches the guide's "do not infer"; **confirm this with the supervisor.** The spans of both annotators are kept. A person's adjudication overrides both.
- **Quotes, not offsets.** The LLMs return exact quotes. `annotation/align.py` finds each quote in the stored text, tolerating changed whitespace and quotation marks, trailing punctuation and "…" elisions. A quote that cannot be found is dropped and recorded as `quote_not_found`. Span offsets therefore always refer to the stored normalized text, as the annotation guide requires.
- **The PII gate is enforced, not just documented.** Source-A CVs are sent to an LLM only after a passing PII-verification record for their `preprocessing_version`: at least 30 real CVs and recall ≥ 0.98 for e-mail, phone and name. Only the aggregate counts are stored; the evaluation's leak list names people. As a second layer, cv-analyzer re-runs the contact detectors and refuses text that still contains an e-mail, phone, URL or ID number (`pii_residue`). None of the 50 synthetic de-identified CVs triggered it.
- **Labels are tied to versions.** An annotation or adjudication counts only for the CV's current `preprocessing_version` and the active framework. Reprocessing a CV or publishing a new framework sends it back to the queue instead of mixing labels made on different text or rubrics.
- **Only Ready CVs are annotated.** CVs flagged NeedsReview by preprocessing are not sent to the LLMs. Table 3.2 counts them as excluded for format errors.
- **Near-duplicates.** These use character 5-gram MinHash with exact Jaccard ≥ 0.8, plus TF-IDF word cosine ≥ 0.9. The roadmap's "embedding cosine" can be added once Phase 6 has encoders; the manifest records the method.

## What changed

### cv-analyzer (`src/cv_analyzer/annotation/`)

- `POST /annotate`: `{annotator, guideline_version, framework, document: {text, sections}}` in, and seven checked labels out, each `{group, level, spans: [{start, end, section, indicator}], rationale, issues}`. The response also carries the model metadata.
  - Errors: `annotator_not_configured` (503), `pii_residue` (422), `llm_unavailable` and `llm_invalid_output` (502).
  - The service stays stateless and never logs text or replies.
- An invalid reply gets one repair turn. A group's issues stay visible: `missing_group`, `invalid_level`, `quote_not_found`, `unknown_indicator`, `missing_span`, `duplicate_group`.
- `/health` lists the configured annotators (model, prompt, endpoint host; never the key).

### API

New tables:

- `cv_annotation_tasks`: the queue, one row per document × annotator;
- `cv_annotations`: immutable records of each annotator's labels;
- `cv_adjudications`: one per document × group × version. A check constraint requires spans exactly when the level is 1–3;
- `cv_review_requests`;
- `cv_pii_verifications`.

`cv_documents.provenance` records where an imported document came from. Deleting a CV, or withdrawing consent, cascades to all annotation rows.

`CvAnnotationWorker` runs tasks with bounded concurrency (`Cv:Annotation:Concurrency`, default 2) and retries LLM outages (`MaxAttempts`).

| Endpoint | Who | Purpose |
| --- | --- | --- |
| `GET /api/admin/annotation/summary` | Admin, Annotator | Counts by state, tasks and errors, group outcomes, models, PII-gate status |
| `POST /api/admin/annotation/runs` | Admin | Queue both annotators for sources A/B/D or for given CVs (`rerun` to annotate again) |
| `GET /api/admin/annotation/documents[/{id}]?purpose=` | Admin, Annotator | Queue, and one CV with both annotators, resolutions and indicators (audited) |
| `PUT/DELETE /api/admin/annotation/documents/{id}/groups/{group}` | Admin, Annotator | Record or withdraw a person's decision (`disagreement`, `test_review`, `correction`) |
| `POST /api/admin/annotation/review-requests` | Admin | Require a person to confirm all seven groups of these CVs (test split) |
| `GET/POST /api/admin/annotation/pii-verifications` | Admin | Record real-CV PII recall per preprocessing version |
| `GET /api/admin/annotation/export?purpose=&sources=` | Admin | Dataset as JSON lines: text, both annotators, adjudications, gold, provenance (audited) |
| `POST /api/admin/cv/import` | Admin | Import source B (public resume, provenance and licence required), C (job posting) or D (synthetic) through the same preprocessing |

### UI: `/admin/annotation` (sidebar "CV annotation")

- **Overview:**
  - PII verification: paste the JSON printed by `evaluate.py`; only the counts are sent;
  - run the annotators;
  - request test-set review from `review-request.json`;
  - export the dataset.
- **Adjudication queue:**
  - the CV text, with annotator A's spans underlined, B's shaded, and the reviewer's own evidence highlighted;
  - each group with both levels, rationales and issues.

  Deciding a group starts from both annotators' evidence. To add evidence, select text in the CV and choose an indicator. A level 1–3 cannot be saved without a span. After each decision, the next group that needs a person opens.

The page is under the Admin layout. The API also accepts the `Annotator` role, but the UI route does not yet.

### Research scripts (`src/cv_analyzer/research/`)

| Script | Purpose |
| --- | --- |
| `iaa.py` | Thesis Table 3.2 from the export: gold 7 × 4 distribution, QWK per group with bootstrap CI, Krippendorff α (ordinal), level-0 agreement and κ, adjudication rate and reasons, span token F1, level-0 rate, spans per label, excluded CVs. QWK and α match scikit-learn and the `krippendorff` package on a reference set (tested). |
| `splits.py build` | Groups CVs by pseudonym and near-duplicates. Only complete source-A CVs go to val/test; B/D go to train and C to pretrain. Placement is a seeded hash, so it is stable as data grows. Writes `manifest.json` (no text), the split JSONL files and `review-request.json`. |
| `splits.py lock` | Freezes the test set; refused while any test CV lacks human review. Later builds keep exactly the locked test set. |
| `splits.py check` | Leak checks on a manifest; CI runs it on every `data/cv-dataset/*/manifest.json`. It checks: non-A or synthetic CVs in val/test, a pseudonym or near-duplicate cluster across splits, pretrain text of an evaluation CV, the lock (IDs and text hash), and human review of test CVs. |
| `eda.py` | Thesis §3.3: token lengths, section rates, bilingual share, AI-tool frequencies from the dictionary, vocabulary overlap between levels, and shortcut candidates (words nearly exclusive to one level). It leaves out the test split when given a manifest. |
| `synthetic_llm.py` | Source D: CVs written by an LLM for target levels. It cycles a focus group through levels 1–3 so every cell gets examples, renders DOCX with invented contacts, records provenance and optionally imports through the API. |

## Workflow

1. **Consent.** Publish the consent form (Phase 3), covering the LLM endpoint you will use.
2. **Collect CVs.** Participants upload at `/candidate/cv`.
3. **PII recall on real CVs.** Hand-label ≥ 30 source-A CVs in `data/cv-private/gold.jsonl`, then run:

   ```bash
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.evaluate data/cv-private --min-recall 0.98
   ```

   Paste the printed JSON at `/admin/annotation` → PII recall. If recall is below 0.98, fix the detector, raise `preprocessing_version` and reprocess.
4. **Pilot.** Annotate ~20 CVs: run the annotators on a few CVs (`documentIds`), adjudicate, and run `iaa.py`. Revise the prompt, as a new prompt version, or the guide before scaling up (roadmap §8.1).
5. **Annotate all CVs.** Run the annotators on all Ready source-A CVs (and B/D if used), then work through the adjudication queue.
6. **Build the splits.** Export the dataset to `data/cv-private/`, then:

   ```bash
   python -m cv_analyzer.research.splits build EXPORT.jsonl --out data/cv-private/cvds-v1
   ```

   Paste `review-request.json` at `/admin/annotation`, and review every test CV.
7. **Lock the test set.** Export and build again, then run `splits lock data/cv-private/cvds-v1`. Copy `manifest.json` and `test.lock.json` to `data/cv-dataset/cvds-v1/` and commit them.
8. **Reports.** Run `iaa.py EXPORT --out …` for Table 3.2 and `eda.py EXPORT --manifest … --out …` for §3.3. Fill in the [datasheet](cv-datasheet.md).

## Verification

- **Python:** 13 new tests:
  - annotation: quote alignment, the PII guard, labels and issues, the repair turn, outages, profiles and independence, the API with a stubbed HTTP endpoint;
  - dataset: agreement statistics against reference values, the Table 3.2 report, splits with pseudonym and near-duplicate grouping, locking and leak detection, EDA shortcut detection, synthetic-CV scenarios and rendering.

  `ruff` passes. `test_synthetic_corpus_meets_the_recall_target` fails locally (section order 0.857 < 0.9) **on `main` as well**, so it comes from this machine's OCR/font setup, not from Phase 4. CI on Ubuntu passed it for Phase 3.
- **Backend:** `dotnet test` passes 93 tests (13 new):
  - unit tests of the resolution rule, document states, adjudication validation and annotator-output checks;
  - two Testcontainers tests with a fake annotator: the PII gate (too few CVs, low recall, pass), two annotators reaching `needs_adjudication`, adjudication validation, test review to `complete`, export, audit, and cascade deletion; plus imports (provenance, duplicates, source C not annotated) and an LLM outage retried, then failed, while the other annotator's labels are kept.
- **Schema:** `scripts/verify-schema.sh` passes. It now upgrades a Phase 3 database with a CV row and checks the adjudication evidence constraint, the group and annotator checks, and cascade deletion. `db/schema.sql` was regenerated.
- **Frontend:** `npm run lint`, `npm test` (22 tests, 3 new) and `npm run build` pass.
- **Compose:** `scripts/smoke-stack.py` now checks, against the real cv-analyzer:
  - the PII gate;
  - a recorded verification;
  - an annotation run, which answers `annotator_not_configured` because acceptance has no LLM endpoint;
  - the export, with no PII values in it.

  Passed locally on 2026-12-01 with `VALIDATION_REUSE_IMAGES=1 VALIDATION_TMPFS=1`, because the Docker disk was full; the PII storage scan passed too. Hosted CI has not run on this branch yet.

## Still to do

1. **Collect source-A CVs** (target 200–300, minimum 150) under a consent form that names the LLM endpoint.
2. **Real-CV PII recall (from Phase 3):** ≥ 30 hand-labelled CVs, recall ≥ 0.98 for e-mail, phone and name, and the 50-CV run (text PDF, scanned PDF, DOCX) through the system. Report the results here and in Chapter 3.
3. **Configure two annotators.** Preferably two different models, and decide self-hosted or commercial (this ties into roadmap §8.2 item 2). Then run the ~20-CV pilot.
4. **Confirm with the supervisor:** the adjacent-level rule, and reporting LLM–LLM agreement for RQ1.
5. **Sources B and C:** choose datasets with a verified licence and import them with provenance. Generate source D with `synthetic_llm.py` if class balance needs it.
6. **Build, review, lock and commit** the cvds-v1 manifest. Then run `iaa.py` and `eda.py`, and fill in the datasheet.
7. **UI for the Annotator role:** let non-admin adjudicators reach `/admin/annotation` if people other than the owner will adjudicate.
