# Phase 4 — Annotation, evidence spans and the CV dataset

Status: **tooling complete on 2026-12-01; test set locked on 2026-12-12; dataset cvds-v2 built under guide v4 on 2026-12-13.** Real CVs cannot be collected, so public resumes (source B), most of them translated into Vietnamese, take their place as evaluation data (see [Decisions](#decisions)). Every step from public resume to locked test set has working, tested code. Where the steps that need an LLM endpoint or a person stand:

- sampling and translating the public resumes: 280 profiles on 2026-12-05, 274 of them Ready, and a second sample of 120 longer, AI-rich profiles on 2026-12-12, all Ready (see [Second sample](#second-sample-2026-12-12));
- running the LLM annotators: done on 2026-12-13 for all 394 Ready CVs under guide v4 (see [Guide v4](#guide-v4-2026-12-13)); the 274 were annotated under v3 on 2026-12-06 and the 120 on 2026-12-12;
- adjudication: done on 2026-12-13 for all 394 Ready CVs; person decisions made under earlier guides carry over (see [Guide v4](#guide-v4-2026-12-13));
- quality review of the 6 `too_short` profiles: the project owner excluded all six on 2026-12-07;
- building the splits: cvds-v1 on 2026-12-07 (195 train, 23 validation, 56 test); cvds-v2 on 2026-12-13 against cvds-v1's lock (299 train, 39 validation, the same 56 test), with the 20 pilot CVs kept out of test (see [Splits](#splits-2026-12-07) and [Splits cvds-v2](#splits-cvds-v2-2026-12-13));
- test-set review and lock: done on 2026-12-12; the project owner confirmed all seven groups of the 56 test CVs, with AI-drafted suggestions in view, and the test set is locked (see [Test-set review and lock](#test-set-review-and-lock-2026-12-12));
- reaching N ≥ 150 annotated human-written CVs: 394 Ready CVs are complete; whether they count depends on the supervisor accepting translated public profiles in place of real CVs (item 2 of [Still to do](#still-to-do)).

Of the completion criteria (N ≥ 150, an IAA report, a locked manifest, a leak check in CI), the IAA report, the locked manifest and the leak check are met. N ≥ 150 waits on the supervisor; see [Still to do](#still-to-do).

## Decisions

- **No real CVs: public resumes are the evaluation data** (decided by the project owner on 2026-12-01). Collecting source-A CVs is not possible, so:
  - **Source B is the Djinni Recruitment Dataset**, English part ([Hugging Face](https://huggingface.co/datasets/lang-uk/recruitment-dataset-candidate-profiles-english); Drushchak & Romanyshyn, UNLP 2024). It holds 210,250 anonymised profiles of IT candidates from djinni.co (2020–2023) under the MIT licence. It is the only candidate found that is IT-only, large, already anonymised and clearly licensed. Other Hugging Face resume sets were rejected: they are small, have no licence, or were scraped from resume sites and relicensed by the uploader.
  - **Translation.** Profiles are sampled by role, with data and AI roles weighted up and up to half of each role's profiles mentioning AI. By default, 70% are translated into Vietnamese by an LLM and 30% stay in English; Vietnamese IT CVs are often written in English. Each profile is imported once, in one language. The LLM sees only de-identified text, and a translation is rejected if it changes placeholders, its length is implausible, it is not Vietnamese, or it contains an identifier.
  - **Evaluation sets.** `splits.py build --eval-sources A,B` lets B into validation and test; synthetic CVs (D) never enter them. The manifest and the lock record the policy, and `check` enforces it. A resume and any translation of it share a split through the provenance `origin`. `--not-in-test` keeps named CVs, such as the pilot, out of test; the manifest lists them and `check` enforces it.
  - **Consequences for the thesis.** The claim becomes a method evaluated on human-written public profiles, not on real student CVs. Djinni profiles are shorter (median about 750 characters) and less sectioned than full CVs, come from the Ukrainian IT market, and 70% are machine-translated. These are limitations for Chapter 3, and generalisation to real Vietnamese CVs becomes future work. **Confirm this framing with the supervisor.**
  - The source-A path (consent, PII gate, `/candidate/cv`) stays in place, unused.
- **Two LLM annotators, with a person adjudicating** (roadmap §8.2 item 1, decided by the project owner on 2026-12-01). This replaces both Label Studio and the thesis's two human annotators. Two independently configured LLMs label every CV; a person decides the groups they disagree on, and confirms every group of every test-set CV. Consequences for the thesis:
  - **RQ1 measures model–model agreement.** QWK, α and the level-0 agreement in Table 3.2 compare LLM A with LLM B, not two people. The report says so, and Chapter 3 should too.
  - **Tier 3 bias.** Gold labels that come from LLMs favour the LLM classifier of Phase 6. Requiring human review of the whole test set limits this. Report how often the reviewer changed an agreed LLM label (reason `correction` or a changed level under `test_review`).
  - **Independence.** The two annotators must differ in model or prompt. cv-analyzer refuses to start with two identical profiles. By default A uses `rubric-v4` (group by group against the rubric) and B uses `evidence-v4` (collect passages first, then map them); the v1–v3 prompts, used in the pilot, its reruns and the runs under v3, can still be chosen with `CV_ANNOTATOR_<A|B>_PROMPT`. Two different models are better than two prompts on one model.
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

  The thesis does not say what to do with adjacent levels. Taking the lower one never claims more than both annotators found, which matches the guide's "do not infer"; **confirm this with the supervisor.** The spans of both annotators are kept, except those that cite an indicator above the resolved level (since 2026-12-07); a level 1–3 left with no span goes to a person. A person's adjudication overrides both.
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
| `PUT/DELETE /api/admin/annotation/documents/{id}/groups/{group}` | Admin, Annotator | Record or withdraw a person's decision (`disagreement`, `test_review`, `correction`); a level 1–3 is refused unless a span cites an indicator at its level and none above it (guide v3) |
| `POST /api/admin/annotation/review-requests` | Admin | Require a person to confirm all seven groups of these CVs (test split) |
| `GET/POST /api/admin/annotation/pii-verifications` | Admin | Record real-CV PII recall per preprocessing version |
| `GET /api/admin/annotation/export?purpose=&sources=` | Admin | Dataset as JSON lines: text, both annotators, adjudications (with each decision's note and guideline version), gold, provenance (audited) |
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
| `splits.py build` | Groups CVs by pseudonym, provenance origin and near-duplicates. Only complete CVs of the evaluation sources (`--eval-sources`, default A; use `A,B`) go to val/test; other sources go to train, C to pretrain, D never to evaluation. Placement is a seeded hash, so it is stable as data grows. CVs named with `--not-in-test` (JSON lists of IDs, such as `pilot-20.json`) go to validation or train instead of test. Writes `manifest.json` (no text), the split JSONL files and `review-request.json`. |
| `splits.py lock` | Freezes the test set; refused while any test CV lacks human review. Later builds keep exactly the locked test set. |
| `splits.py check` | Leak checks on a manifest; CI runs it on every `data/cv-dataset/*/manifest.json`. It checks: CVs outside the recorded evaluation sources, or synthetic CVs, in val/test; a pseudonym, origin or near-duplicate cluster across splits; pretrain text of an evaluation CV, the lock (IDs and text hash), and human review of test CVs. |
| `eda.py` | Thesis §3.3: token lengths, section rates, bilingual share, AI-tool frequencies from the dictionary, vocabulary overlap between levels, and shortcut candidates (words nearly exclusive to one level). It leaves out the test split when given a manifest. |
| `public_resumes.py` | Source B. `sample` downloads the Djinni parquet file once, pinned to the dataset revision (its SHA-256 goes into `sample.json`), and draws profiles by role quota in seeded-hash order of their IDs; `--exclude` skips the profiles of an earlier `sample.jsonl` and `--min-chars` keeps only longer profiles. It needs `pyarrow` from `requirements-dev.txt`. An interrupted download resumes with a range request, and the file is used only if its size and SHA-256 match the repository's record; `--parquet` takes a copy downloaded another way. An earlier version paged through the datasets-server API and was rate-limited (HTTP 429). `translate` de-identifies each profile, translates it (or keeps it in English), renders a DOCX, records provenance (dataset revision, licence, record ID, translator model and prompt) and optionally imports it as source B. `--limit N` stops after N new profiles, taking roles in turn, for a spot-check; a later `--upload` run imports them too. |
| `synthetic_llm.py` | Source D: CVs written by an LLM for target levels. It cycles a focus group through levels 1–3 so every cell gets examples, renders DOCX with invented contacts, records provenance and optionally imports through the API. |

## Workflow

1. **Sample public resumes.** Draw the profiles (about 280 with the default role quota) into the git-ignored `data/cv-private/`:

   ```bash
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.public_resumes sample --out data/cv-private/djinni
   ```

   Check `sample.json` for shortfalls. Use a larger quota (`--quota "Data Science=60,…"`) to reach N ≥ 150 after exclusions.
2. **Translate and import.** Set all three `CV_TRANSLATE_*` values, using a model other than the two annotators'. Any value left unset falls back to `CV_LLM_*`, which is annotator A's. Translate a few profiles first and read them against their originals:

   ```bash
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.public_resumes translate --out data/cv-private/djinni --limit 10
   ```

   Then import everything:

   ```bash
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.public_resumes translate --out data/cv-private/djinni \
     --upload http://localhost:5080 --token "$ADMIN_TOKEN"
   ```

   The import run first imports the profiles you already checked, from their saved DOCX files, then carries on with the rest. Profiles already done are skipped, so a stopped run can be resumed. To redo a translation you rejected, delete its line from `provenance.jsonl` before the import run.
3. **(Only with real CVs)** Consent, collection at `/candidate/cv` and the PII-recall check (`research/evaluate.py`, ≥ 30 hand-labelled CVs) are needed before any source-A CV goes to an LLM.
4. **Pilot.** Annotate ~20 CVs: run the annotators on a few CVs (`documentIds`), adjudicate, and run `iaa.py`. Revise the prompt, as a new prompt version, or the guide before scaling up (roadmap §8.1).
5. **Annotate all CVs.** Run the annotators on all Ready source-B CVs (and A/D if used), then work through the adjudication queue.
6. **Build the splits.** Export the dataset to `data/cv-private/`, then:

   ```bash
   python -m cv_analyzer.research.splits build EXPORT.jsonl --out data/cv-private/cvds-v1 --eval-sources A,B \
     --not-in-test data/cv-private/djinni/pilot-20.json
   ```

   Paste `review-request.json` at `/admin/annotation`, and review every test CV.
7. **Lock the test set.** Export and build again, then run `splits lock data/cv-private/cvds-v1`. Copy `manifest.json` and `test.lock.json` to `data/cv-dataset/cvds-v1/` and commit them.
8. **Reports.** Run `iaa.py EXPORT --out …` for Table 3.2 and `eda.py EXPORT --manifest … --out …` for §3.3. Fill in the [datasheet](cv-datasheet.md).

## Verification

- **Python:** 16 new tests:
  - annotation: quote alignment, the PII guard, labels and issues, the repair turn, outages, profiles and independence, the API with a stubbed HTTP endpoint;
  - dataset: agreement statistics against reference values, the Table 3.2 report, splits with pseudonym and near-duplicate grouping, locking and leak detection, EDA shortcut detection, synthetic-CV scenarios and rendering, evaluation on public resumes with a resume and its translation kept together, development CVs kept out of test, and sampling, de-identification before translation and translation checks for public resumes.

  A live run sampled 9 real Djinni profiles and rendered them in English; they went through preprocessing with no personal data found and no quality flags.

  `ruff` passes. `test_synthetic_corpus_meets_the_recall_target` fails locally (section order 0.857 < 0.9) **on `main` as well**, so it comes from this machine's OCR/font setup, not from Phase 4. CI on Ubuntu passed it for Phase 3.
- **Backend:** `dotnet test` passes 93 tests (13 new; 94 since the span fix of 2026-12-07):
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

## Pilot (2026-12-05)

**Setup**
- Source B: 280 profiles were translated by `openai/gpt-4.1` and imported. 274 are Ready; 6 are flagged `too_short` and wait for quality review.
- Annotator A: `gemini-4-hydrogen` with `rubric-v1`, called through Google's API directly, without a seed.
- Annotator B: `qwen4-35b-a3b-q4kxl-ple-q8` with `evidence-v1`, self-hosted on llama.cpp.
- 20 Ready CVs, picked with seed 7: every role, plus a second Data Science and a second Data Analyst CV; 14 Vietnamese and 6 English; 11 mention AI terms. The list is in the git-ignored `data/cv-private/djinni/pilot-20.json`.

**Run**
- All 40 tasks finished in about 10 minutes. The median task took 8 s for A and 21 s for B.
- One B call hit its 150 s timeout and one A call failed once. Both succeeded when the worker retried them.

**Agreement before adjudication** (`iaa.py --sources B`)
- 130 of 140 groups agreed, and 1 was resolved by the adjacent-level rule. 9 groups in 7 CVs need adjudication, all of them 0 against evidence.
- Agreement on level 0 against evidence was 0.94, with κ 0.54. Krippendorff's α was 0.55 (95% CI 0.21–0.77). Span token F1 was 0.61.
- B is the more lenient annotator. It gave a level above 0 to 15 groups, A to 6. In each of the 9 disagreements B saw evidence and A did not.

**Where the annotators diverge.** The guide does not settle three kinds of case:
1. **What counts as AI.** Examples: a Markov-chain attribution model or a pricing algorithm, an OpenCV (`cv2`) library counted as an "AI tool", and building a chatbot when the CV does not say it uses AI.
2. **The least evidence for Basic.** A single bullet that names a task and its context, such as "NLP of informational sources in three languages" or "created an internal chatbot". B accepts it as Basic; A asks for concrete actions.
3. **The scope of DATA.** General data work, such as SQL analysis or maintaining a MySQL database, set against the AI-related data handling the indicators describe.

**Adjudication.** All 20 CVs are complete. Of the 9 groups decided, 6 sided with B and 3 with A. Against the final labels over all 140 groups, B matched 137 and A matched 133. The A–B agreement figures above don't change, because they are measured before adjudication. The decisions imply these rules; they still need confirming, because no notes were recorded:
1. **What counts as AI.** A model built from data counts as AI work, including a Markov-chain attribution model and a pricing algorithm (FOUNDATION 2, APPLICATION 2). Building a chatbot is applying AI (APPLICATION 1), but not evidence of using an AI tool (TOOLS 0). A programming library such as OpenCV is not an AI tool (TOOLS 0); using it counts under APPLICATION.
2. **Basic.** One bullet that names an AI task and its context is enough for Basic ("NLP of informational sources in three languages" → APPLICATION 1). So is a project described with its AI benefit (APPLICATION.1.2), even without a personal technical role.
3. **DATA.** Analysing data, for example with SQL, counts at Basic even without AI. Maintaining a database or preparing data for upload does not.

**Class balance after adjudication.** The gold level-0 rate is 0.91. The labels above 0 are 8 Basic and 4 Intermediate, with no Advanced; 6 of them are in APPLICATION.

**Rerun with the confirmed rules.** The project owner confirmed the three rules. They became guide `cv-guide-v2` and prompts `rubric-v2` and `evidence-v2`, and the same 20 CVs were annotated again:

| | v1 | v2 | v3 (draft) |
|---|---|---|---|
| Krippendorff α (A–B) | 0.55 (0.21–0.77) | 0.85 (0.64–0.97) | 1.00 (1.00–1.00) |
| Level 0 against evidence | 0.94, κ 0.54 | 0.97, κ 0.84 | 1.00, κ 1.00 |
| Groups with 0 against evidence | 9 | 4 | 0 |
| Span token F1 | 0.61 | 0.73 | 0.82 |
| Matches with the 9 human decisions | A 3, B 6 | A 6, B 8 | A 9, B 9 |

The v3 column comes from the rerun under guide v3, described below.

The rules were drawn from these same 20 CVs, so the v2 figures are optimistic. The honest measure is agreement on CVs outside the pilot.

Three of the four remaining disagreements are in DATA, where A still rejects data analysis that B accepts. The fourth is a duty statement ("my main tasks are training and evaluating models"), which B accepts as FOUNDATION 1. Two of the four were already covered by the human decisions; the other two CVs need adjudication. Both annotators sometimes cite an indicator from a higher level than the label it supports.

**Guide v3 (draft, 2026-12-06).** [Guide v3](annotation-guide.md#versions) and prompts `rubric-v3` and `evidence-v3` add rules for lines in a list of duties, task context outside the quote, indicator levels, what counts as a technical choice, statistical tests, bots that are not chatbots, and the scope of DATA. Under v3 the .NET developer's DATA is 0, and the duty statement counts as the candidate's action, at Basic if a level-1 FOUNDATION indicator fits. v3 is the default, pending the project owner's confirmation. The API now records `cv-guide-v3`, so the 20 pilot CVs were annotated again; the human decisions carried over. Two of them cite an indicator above their label, which v3 forbids: DATA on the card-projects analyst's CV (`DATA.2.3` at level 1) and APPLICATION on the lead data analyst's CV (`APPLICATION.3.1` at level 2). Both were re-saved on 2026-12-06 with `DATA.1.1` and `APPLICATION.2.1`, keeping their levels.

**Rerun under v3 (2026-12-06).** The 20 pilot CVs were annotated again with `rubric-v3` and `evidence-v3`. The 40 tasks took 5 minutes, with no errors.
- No group was 0 against evidence, so none needed adjudication. Both annotators matched all 9 human decisions. The two disagreements left were adjacent levels on the computer vision engineer's CV, the one with the duty statement. A gave 1 and B gave 2, in FOUNDATION and in APPLICATION, and both groups resolved to Basic. α rounds to 1.00 (0.9992) because almost every label is 0, and the ordinal metric then weighs a 1 against a 2 lightly.
- The cases v2 left open settled as v3 intends. The .NET developer's DATA is 0 by agreement, and the duty statement is FOUNDATION 1.
- No annotator span cited an indicator above its label, and every label above 0 had a span at its level.
- Outside the cases the guide names, only one label changed from v2: B raised that CV's APPLICATION from 1 to 2, which caused the second disagreement.
- These figures don't show that v3 generalises. Its examples come from these CVs, levels included, so the annotators had been shown the answer to most of the cases they had disagreed on. Agreement has to be measured on CVs outside the pilot.
- One gold label has changed without anyone looking at it. On the product-analytics Data Science CV, both annotators gave DATA 2 under v1 and have given DATA 1 since v2. The line is "A/B testing analysis, product metrics monitoring, and issues investigation using Python, Excel, and SQL"; it names tools but no method. That fits v3's rule for Intermediate, but the label is still worth checking.

**Held-out batch (2026-12-06).** To measure agreement outside the pilot, 40 of the 254 other Ready CVs were annotated under v3. They were drawn with seed 23, in proportion to AI mention and language: 21 mention AI, and 29 are in Vietnamese. The list is in the git-ignored `data/cv-private/djinni/holdout-40.json`. All 80 tasks finished. The Mac slept twice during the run, and the calls that failed when it woke succeeded when the worker retried them.

| | Pilot, v1 | Held-out batch, v3 |
|---|---|---|
| CVs | 20 | 40 |
| Krippendorff α (A–B) | 0.55 (0.21–0.77) | 0.84 (0.69–0.93) |
| Level 0 against evidence | 0.94, κ 0.54 | 0.97, κ 0.84 |
| Groups needing adjudication | 9 of 140, in 7 CVs | 8 of 280, in 7 CVs |
| Span token F1 | 0.61 | 0.74 |

Both columns are out of sample: neither guide drew its rules from the CVs it is measured on here.
- All 7 CVs that need adjudication mention AI. On the 19 that don't, the annotators agreed on every group. B is still the more lenient annotator: it saw evidence in 7 of the 8 groups, and it gave 30 labels above 0 to A's 24.
- No annotator span cited an indicator above its label.
- TOOLS has a QWK of 0.00 because its only label above 0 in the batch is one of the disagreements. Exact agreement on TOOLS is 0.975.
- Most of the 8 groups are cases v3 does not cover:
  1. **The scope of DATA (3).** User testing with visually impaired users (Design); SQL used to prepare and check test data (QA Automation); processing time series while building forecasting models (Data Science).
  2. **Work around AI rather than with it (2).** A designer's UX tasks on an AI notetaker product (APPLICATION). A product feature that uses an AI moderation service (TOOLS; both annotators gave APPLICATION 1). Read strictly, v3 gives TOOLS 0 here, because the quote describes the product rather than an action by the candidate, and the project exception covers only APPLICATION.1.2. The decision went the other way (see below).
  3. **New kinds of evidence (2).** Teaching a university course in probability, statistics and neural networks (FOUNDATION). A course project that trained four classifiers: both annotators gave the coursework FOUNDATION 1, and B also counted the training as APPLICATION 1.
  4. **The chatbot rule (1).** "Telegram chatbots" in a list of integrations. A applied "take a chatbot to handle free text"; B applied "a bare 'Telegram bots' is not a chatbot".
- All 5 adjacent disagreements are A 1 against B 2. They come from three CVs that describe ML models the candidate built for real products, two of them with a result: "I created a churn model that improved the company's Fund Under Management by over 3 million dollars"; "the ML model halved the chargeback rate". B reads v3's "an improvement they made and put into use" as covering these, while A asks for a named method. The adjacent-level rule resolves all five to Basic. If they are Intermediate, the rule is costing the dataset Intermediate labels, which are already scarce.
- If rules are drawn from these 40 CVs, the batch becomes development data, as the pilot did. Its figures then remain the measure for v3 only: a new guide version needs a fresh held-out batch, and these 40 CVs must stay out of the test set.

**Adjudication of the held-out batch.** All 8 groups were decided, each with a note, and all 40 CVs are complete. Three decisions were then re-saved to follow v3 (below). The final decisions side with B in 6 groups and with A in 2. Against the final labels over all 280 groups, A matched 274 and B 273. The adjacent-level rule took A's level in all 5 adjacent cases, which cancels out B's lead in the decisions. The export still drops the notes; they were read from the database.
- **Consistent with v3.**
  - A designer's work on an AI product is not applying AI (APPLICATION 0). The note: working on an AI product does not show AI competency, and a project name or job title alone does not give Basic.
  - "Telegram chatbots" in a list of integrations is no evidence (APPLICATION 0).
  - SQL used to prepare and check test data is DATA 1.
  - A course project that trains classifiers is APPLICATION 1.
- **Beyond v3.**
  - Organising user testing and using the findings to identify product problems counts as collecting data (DATA 1, `DATA.1.1`).
- **Re-saved to follow v3 (2026-12-06).** These three decisions went beyond what v3 allows, and the project owner chose to keep v3 and re-save them. Each new note gives the reason.
  - **The AI moderation feature, TOOLS 1 → 0.** The original note read the project as one the candidate helped build, so its features counted as their work. v3 asks for the candidate's action inside the quote, and the project exception covers only APPLICATION.1.2.
  - **Teaching probability, statistics and neural networks at a university for six years, FOUNDATION 2 → 1 (`FOUNDATION.1.1`).** v3's Intermediate needs independent application with a technical choice or a check, and none of `FOUNDATION.2.1`–`2.3` describes teaching. The decision cited `FOUNDATION.1.1`, which v3 does not allow for a level-2 label.
  - **The forex ML engineer, DATA 3 → 1 (`DATA.1.1`).** The decision cited `DATA.3.1` (design a data pipeline with quality checks). The quoted line describes developing forex models and processing and forecasting time series. It shows no pipeline design, quality check or broader scope, and the original note judged the CV as a whole ("fairly strong and diverse evidence of data competence"). It was the only Advanced label in the 60 annotated CVs, and it was higher than that CV's FOUNDATION 2 and APPLICATION 1.
- **Gold labels for the 40 CVs.** The level-0 rate is 0.90; the labels above 0 are 23 Basic and 5 Intermediate, with no Advanced. All 17 decisions across the 60 annotated CVs now follow v3's indicator rule. The decisions before the re-saves are kept in the git-ignored `data/cv-private/adjudications-backup-2026-12-06.json`.

## Full run (2026-12-06)

The other 214 Ready CVs were annotated under v3, so all 274 Ready CVs now have both annotations. The 6 `too_short` profiles are not Ready and were not annotated. The list is in the git-ignored `data/cv-private/djinni/rest-214.json`: 110 of the CVs mention AI, and 154 are in Vietnamese. The 428 tasks took 69 minutes. None of B's calls failed. 32 of A's calls failed with `llm_unavailable`, 22 of them in the last six minutes, and 3 tasks used up their three attempts; all three succeeded when queued again. The analyzer's log doesn't record the cause. The exports and `iaa.py` reports are in the git-ignored `data/cv-private/full/`.

| | Held-out batch | Other 214 | All 254 outside the pilot |
|---|---|---|---|
| Krippendorff α (A–B) | 0.84 (0.69–0.93) | 0.82 (0.76–0.86) | 0.82 (0.77–0.86) |
| Level 0 against evidence | 0.97, κ 0.84 | 0.96, κ 0.81 | 0.97, κ 0.81 |
| Groups needing adjudication | 8 of 280, in 7 CVs | 54 of 1,498, in 43 CVs | 62 of 1,778, in 50 CVs |
| Span token F1 | 0.74 | 0.72 | 0.73 |

The column for all 254 CVs is the figure to cite for v3. v3 drew no rule from these CVs and has not changed since they were annotated.
- The other 214 CVs give the same agreement as the held-out batch, within its confidence interval, and the larger sample narrows the interval from 0.24 wide to 0.09.
- All 54 new groups are 0 against evidence. No pair is two or more levels apart, and no label is missing or invalid. B is still the more lenient annotator: it saw evidence in 46 of the 54, and it gave 178 labels above 0 to A's 140.
- CVs that mention AI hold most of the flags: 27 of the 74 Vietnamese ones and 8 of the 36 English ones needed a person, against 8 of the 104 CVs without AI terms.
- 32 groups were one level apart. B gave the higher level in 29 of them, 26 of which are A 1 against B 2. Across all 254 CVs, B was higher in 34 of 37 adjacent pairs, and in each of those the adjacent-level rule took A's level.
- No Advanced label survives. One annotator gave Advanced 5 times, A twice in DATA and B three times in FOUNDATION and APPLICATION. Each time the other gave Intermediate, so the adjacent-level rule made all five Intermediate.
- No annotator span cited an indicator above its label, and every label above 0 had a span at its level.
- CRITICAL_THINKING has a QWK of 0.00: its only labels above 0 are three of B's, and all three are disagreements. Neither annotator gave ETHICS a label above 0.

**The 54 groups that needed a person**, sorted by kind of case from the quotes and the annotators' rationales:
1. **Profile and summary lines (15).** A self-description that names AI or data work but no task or project, such as a Data Scientist's two years of commercial work in NLP, computer vision and recommender systems, or "I have successfully designed and implemented various machine learning-based solutions for internal product development". B applies v3's "one bullet that names an AI task and its context"; A calls these general claims. v3 says that a line in a list of duties is the candidate's action, but says nothing about a line in a profile.
2. **The scope of DATA (12).** User research, NPS and heatmaps, and marketing tools such as SimilarWeb and Ahrefs (6). Engineering or operations work that touches data, such as BI reports and OLAP cubes, merging live data, reading logs, or "a cross-browsing matrix based on usage data" (5). Automatic labelling of video (1). The held-out decision that user testing is DATA 1, which went beyond v3, bears on the first kind.
3. **Courses, theses and teaching (9).** MicroMasters projects, a five-month Data Scientist programme, a graduation thesis on licence-plate detection, ML courses taken during a PhD, and teaching regression with Monte Carlo simulation. Each was counted by one annotator only, under FOUNDATION, APPLICATION or FUTURE_OF_WORK (`FUTURE_OF_WORK.1.3`, AI learning with specified content). On one CV, A counted a line as FOUNDATION 1 and B counted the same line as APPLICATION 1.
4. **Model work with no method named (6).** Building models that predict customer default at a credit company; training neural networks for smart doorbells and surveillance cameras. v3 counts a fitted model as AI work and a named method as Intermediate, but doesn't say whether model work alone is FOUNDATION 1 or 0. The annotators split both ways: A gave FOUNDATION 1 in two cases, B in four.
5. **Work on or around an AI product (6).** A product manager on an ML app, documentation for ML services, QA validation of AI models, being "involved in" AI projects, and a project list that names algorithms but not the candidate's part.
6. **CRITICAL_THINKING (3).** Checks on a model the candidate built or tested: a recall target with a latency limit, validation conclusions, probing what a form-recognition service can and cannot do. B counts them; A looks for checks on an AI tool's output.
7. **What counts as AI (2).** Text mining listed beside daily web-scraping scripts, and a bare mention of building predictive models in a list of analysis tasks.
8. **TOOLS (1).** A brand mascot made with AI, with no tool named.

**Adjudication of the full run (2026-12-06).** An AI assistant (Claude) drafted a decision for each of the 54 groups. It read each CV in full against v3, the 17 earlier decisions and the labels both annotators had agreed on. The project owner had the draft saved unchanged, as one batch. The draft gives the quote, indicator, note and rule for each group; it is in the git-ignored `data/cv-private/full/suggested-decisions-v3.md`. The 17 decisions from before are kept in the git-ignored `data/cv-private/adjudications-backup-2026-12-06-before-full-run.json`.
- 26 groups are Basic and 28 are 0. The decisions side with A in 34 groups and with B in 16. In the other 4, B gave Intermediate and the decision is Basic. Against the final labels over the 1,498 groups of the 214 CVs, A matched 1,475 and B 1,431; after the 11 corrections and the pipeline decision below, A matches 1,465 and B 1,419.
- v3 settled few of these cases directly, so the draft states ten rules. Four go beyond v3:
  - user research, customer feedback and marketing analytics count as collecting data, following the held-out decision on user testing;
  - data-engineering pipelines and BI reports count as DATA, although v3 excludes software that moves or shows data;
  - coursework with a concrete product counts for FUTURE_OF_WORK (`FUTURE_OF_WORK.1.3`);
  - CRITICAL_THINKING counts checks on AI the candidate uses or tests, not the evaluation of a model the candidate built.
- The project owner confirmed these four rules on 2026-12-06. The guide lists them, with examples from these CVs, under [Rules confirmed after the full run](annotation-guide.md#rules-confirmed-after-the-full-run): a person deciding a group applies them, and the next guide version will include them, with new prompts. v3, its prompts and the API's guideline version (`cv-guide-v3`) are unchanged, so the figures above still describe v3.
- The other six rules read v3 or follow earlier decisions. For example, a profile line counts only if it names a task (14 of those 15 groups are 0), and building a model for a named target in a job is FOUNDATION 1.
- The draft did not revisit labels the annotators agreed on, and a few did not fit the confirmed rules. Both annotators gave FUTURE_OF_WORK 0 to a Machine Learning Engineer CV that lists university NN and ML courses with repositories, which the coursework rule counts. Both gave FUTURE_OF_WORK 1 to a five-month Data Scientist programme that lists what was practised but no project; the decision on that CV's FOUNDATION found the same line had no concrete product.
- An AI assistant then checked every label no person had decided, in the three groups the rules touch, against the four rules. It found 7 conflicts, these two among them, and 9 close calls; the list is in the git-ignored `data/cv-private/full/agreed-label-conflicts-v3.md`. The project owner had the 7 conflicts saved as drafted, as decisions with reason `correction`, on 2026-12-06. Six labels rose from 0 to Basic: 2 in DATA, 3 in FUTURE_OF_WORK and 1 in CRITICAL_THINKING. The Data Scientist programme's FUTURE_OF_WORK fell from Basic to 0, and the note on its FOUNDATION decision lost the sentence saying the programme was counted under FUTURE_OF_WORK 1. The 4 close calls that lean to a change were then saved the same way, each rising from 0 to Basic: 3 in DATA (surveys for user research, preprocessing services for 3D data, one line on building data warehouses) and 1 in FUTURE_OF_WORK (a PhD thesis that applies NLP). The 5 that lean to keeping the label were left as the annotators agreed. All 11 corrections are among the 214 CVs of this run, so the figures for the pilot and the held-out batch are unchanged.
- An AI assistant then reviewed the DATA labels for pipelines that the adjacent-level rule had capped: nine, listed in the git-ignored `data/cv-private/full/pipeline-labels-v3.md`. None of the seven at Basic shows the method, choice or check that Intermediate needs. Of the two at Intermediate, where A gave Advanced, the project owner had one raised to Advanced on 2026-12-07, with reason `disagreement`: a Databricks engineer's project that designed ETL processes and built a quality-control framework for data cleaning (`DATA.3.1`). It is the first Advanced label. The other does not say the candidate designed the pipelines, and stays Intermediate.

The ten rules were drawn from these CVs, and the next guide version will include the four confirmed ones, so these CVs become development data, as the pilot did. Every Ready CV has been annotated under v3, so the next version needs newly sampled profiles to be measured on.

**Gold labels.** All 274 Ready CVs are complete. After the 11 corrections and the pipeline decision, the level-0 rate is 0.89 (0.90 before them), and the labels above 0 are 170 Basic, 38 Intermediate and 1 Advanced. DATA has 89 of them, APPLICATION 67, FOUNDATION 35, TOOLS 8, FUTURE_OF_WORK 7, CRITICAL_THINKING 3 and ETHICS none. Since 2026-12-07 a label the adjacent-level rule sets no longer keeps the spans that cite an indicator above its level; that took 56 spans off 38 labels and changed no level.

## Splits (2026-12-07)

The project owner excluded the 6 `too_short` profiles. They stay NeedsReview and are never annotated, and the manifest lists them as `not_ready`. The splits were built from the export of 2026-12-07 (`data/cv-private/full/export-v3-all-corrected.jsonl`, the state after the pipeline decision) into the git-ignored `data/cv-private/cvds-v1/`:

```bash
python -m cv_analyzer.research.splits build data/cv-private/full/export-v3-all-corrected.jsonl \
  --out data/cv-private/cvds-v1 --eval-sources A,B --not-in-test data/cv-private/djinni/pilot-20.json
```

| Split | CVs | From the pilot | From the held-out batch | From the full run |
| --- | --- | --- | --- | --- |
| train | 195 | 18 | 28 | 149 |
| validation | 23 | 2 | 3 | 18 |
| test | 56 | 0 | 9 | 47 |

- One pilot CV would have gone to test; `--not-in-test` moved it to train, and no other CV moved.
- No near-duplicate pairs were found, and every Djinni profile was imported in one language only, so each group is a single CV.
- The test set has 40 Vietnamese and 16 English CVs; 30 mention AI. Its gold labels above 0 are 34 Basic and 3 Intermediate, none Advanced, and none in CRITICAL_THINKING or ETHICS. 13 of its groups already carry a person's decision.
- `check` reports only that the 56 test CVs lack human review. They are listed in `review-request.json`.

## Test-set review and lock (2026-12-12)

The 56 test CVs were queued for review on 2026-12-07 and the project owner confirmed their groups at `/admin/annotation` between 2026-12-09 and 2026-12-12.

- **How the review was done.** The owner worked from a local worksheet (`data/cv-private/cvds-v1/review-worksheet.html`) that showed, for every group, the current label, both annotators' levels and reasons, and a suggestion drafted by an AI assistant (Claude) from the CV text under guide v3 and the four rules confirmed after the full run (`suggestions-ai-draft.json`). The test labels are therefore not an independent human reading; Chapter 3 and the datasheet must say so.
- **Bulk confirmation.** In 26 CVs where annotator A, annotator B and the suggestion gave every group 0, the remaining 182 groups were saved as 0 in one batch at the owner's request. Each carries the note "Bulk-confirmed at the owner's request: annotators A, B and the AI-draft suggestion all give 0." The other groups were saved by the owner one at a time.
- **Decisions.** All 392 test groups carry a decision: 374 with reason `test_review`, 5 `correction` decisions that fixed review labels breaking the indicator rule (see below), and 13 from the earlier adjudication (12 `disagreement`, 1 `correction`), which count as reviewed. Some of those 13 were among the 54 AI-drafted decisions of the full run.
- **Changes.** 26 of the 392 groups changed level in the review: 25 up and 1 down. 18 of them were labels both annotators agreed on, 6 had been settled by the lower-of-adjacent rule, and 2 were earlier decisions.
- **Test labels.** Above 0: 28 Basic, 16 Intermediate and 4 Advanced. By group: FOUNDATION 10, DATA 14, APPLICATION 14, CRITICAL_THINKING 3, TOOLS 3, FUTURE_OF_WORK 4, ETHICS 0. All four Advanced labels come from two CVs that the review raised from 0: a GIS data scientist (DATA) and an ML engineer and lecturer (FOUNDATION, APPLICATION, FUTURE_OF_WORK).
- **Indicator rule.** Five review labels broke the guide's rule that a level 1–3 needs a span at its level and none above it. The project owner chose the fixes, saved on 2026-12-12 with reason `correction`:
  - `5c1b2099` FOUNDATION stays 2; the span "Trained the model using DecisionTreeClassifier(), …" is re-tagged from `FOUNDATION.1.1` to `FOUNDATION.2.1`;
  - `2695a472` FOUNDATION 3 → 2 and CRITICAL_THINKING 3 → 2, the highest level their spans cite;
  - `2695a472` APPLICATION stays 2; its span is re-tagged from `APPLICATION.3.1` to `APPLICATION.2.2`;
  - `2695a472` FUTURE_OF_WORK 2 → 1, the level of its only span (`FUTURE_OF_WORK.1.3`).

  The export was taken again, and no gold label of the 274 CVs breaks the rule now. The splits were rebuilt against the lock (`--lock`): the test set and its text hash are unchanged, `check` reports no problems, and only the export and `test.jsonl` hashes changed in the committed manifest. The old export is kept as `export-2026-12-12-before-rule-fix.jsonl`.
- **Rebuild and lock.** The export of 2026-12-12 (`data/cv-private/cvds-v1/export-2026-12-12.jsonl`) was built with the same command as on 2026-12-07. The test set is unchanged (the same 56 IDs), the splits are again 195 / 23 / 56, and `check` reports no problems. `splits lock` froze the test set (text hash `72b409ea…`), and `manifest.json` and `test.lock.json` are committed in `data/cv-dataset/cvds-v1/`.

## Second sample (2026-12-12)

The 274 Ready CVs have few labels above level 0, so the project owner chose to add longer, AI-rich Djinni profiles.

- **Draw:** 120 profiles from the same pinned revision, with seed 29, `--min-chars 2000` and `--ai-share 1.0`. `--exclude` skipped the 280 profiles of the first sample, so none is drawn twice. Every one of the 120 mentions AI terms; their median length is 2,519 characters, against 915 in the first sample. The quota leans to the roles where higher levels are likeliest: Data Science 30, Python 15, Data Analyst 12, Lead 10, Product Manager 10, Project Manager 10, Data Engineer 8, Marketing 8, Business Analyst 6, Design 5, HR 3, JavaScript 3. The files are in the git-ignored `data/cv-private/djinni-2/`.
- **Translation:** a spot-check batch of 12, one per role, passed the translation checks, and the other 108 followed. All 120 are Ready: 83 translated into Vietnamese by `openai/gpt-4.1` and 37 kept in English.
- **Splits:** the cvds-v1 test set stays as locked, so these CVs can only go to training and validation. They were chosen for length and AI terms, so training and test no longer share one sampling scheme; the datasheet and Chapter 3 must say so.

**Annotation under v3 (2026-12-12).** The 120 CVs were annotated under `cv-guide-v3`, like the 274. Annotator A's endpoint hit Google's monthly spending cap twice: 98 tasks failed the first time and 27 the second, and all succeeded when queued again after the project owner raised the cap. One of B's tasks failed once and succeeded when queued again. A used about 12,000 tokens per CV, thinking included.

| | All 254 outside the pilot, v3 | Second sample, v3 |
|---|---|---|
| Krippendorff α (A–B) | 0.82 (0.77–0.86) | 0.81 (0.77–0.85) |
| Level 0 against evidence | 0.97, κ 0.81 | 0.92, κ 0.80 |
| Groups needing adjudication | 62 of 1,778 (3%), in 50 CVs (20%) | 65 of 840 (8%), in 53 CVs (44%) |
| Span token F1 | 0.73 | 0.70 |

- α held, but the share of groups needing a person more than doubled: these CVs are longer and all mention AI.
- B gave the higher level in 59 of the 65 groups. By group: DATA 18, FOUNDATION 17, FUTURE_OF_WORK 15, APPLICATION 12.
- FUTURE_OF_WORK had a QWK of 0.09: B counted self-study AI courses, and A did not. The project owner confirmed on 2026-12-13 that self-study AI courses count (see [Guide v4](#guide-v4-2026-12-13)).
- A draft queue of the 65 groups and an AI-sorted review of 42 earlier FUTURE_OF_WORK labels that mention courses (git-ignored, `data/cv-private/full/adjudication-queue-sample2.md` and `fow-selfstudy-review.md`) were never decided: guide v4 replaced them.

## Guide v4 (2026-12-13)

The project owner chose to release the rules confirmed since v3 as `cv-guide-v4` and to annotate every Ready CV again, so that all labels share one guide. Decisions of 2026-12-13:
- a bare list of AI course titles counts for FUTURE_OF_WORK 1, like any self-study AI course;
- Kaggle competitions and hackathons with a machine-learning task count as AI learning, FUTURE_OF_WORK 1 and no higher on that basis;
- the six readings of v3 that the full run's decisions used are written into the guide;
- teaching an AI subject stays FOUNDATION 1 (`FOUNDATION.1.1`), following the held-out decision.

[Guide v4](annotation-guide.md#rules-from-the-full-run-and-the-second-sample) and prompts `rubric-v4` and `evidence-v4` add these rules to v3, with the four rules confirmed on 2026-12-06. The API records `cv-guide-v4`, so every Ready CV went back to the annotators. Person decisions are tied to the framework version, not the guide, so they carried over.

**Spot run.** 10 CVs were annotated first, chosen to test the new rules. The self-study, course-list, Kaggle and hackathon cases moved from FUTURE_OF_WORK 0 to 1 by agreement, and two controls (Prometheus the monitoring tool, a marketing course) stayed 0. Two CVs needed a person: a MicroMasters programme in ML, counted by A only, and hackathons with awards, counted by B only.

**Full run.** The other 384 Ready CVs were queued at 00:48 UTC. All 788 tasks finished by 03:48 UTC with no errors. A used 4.4 million tokens (11,300 per CV) and B 4.0 million.

| | Second sample, v3 | Second sample, v4 | All 394, v4 |
|---|---|---|---|
| Krippendorff α (A–B) | 0.81 (0.77–0.85) | 0.87 (0.83–0.90) | 0.86 (0.83–0.89) |
| Level 0 against evidence | 0.92, κ 0.80 | 0.94, κ 0.85 | 0.96, κ 0.86 |
| Groups needing adjudication | 65 of 840 (8%), in 53 CVs | 49 of 840 (6%), in 39 CVs | 107 of 2,758 (4%), in 82 CVs |
| Span token F1 | 0.70 | 0.69 | 0.72 |
| QWK, FUTURE_OF_WORK | 0.09 | 0.95 | 0.92 |

- The v4 figures are in-sample: every Ready CV has now given rules to some guide version (the pilot to v2 and v3; the held-out batch, the full run and the second sample to v4). They overstate how v4 does on new CVs. The out-of-sample figure for v3 remains α 0.82 on the 254 CVs outside the pilot; v4 has none until newly sampled CVs are annotated.
- QWK across the 394 CVs: FOUNDATION 0.84, DATA 0.83, CRITICAL_THINKING 0.54, APPLICATION 0.83, ETHICS 1.00, TOOLS 0.87, FUTURE_OF_WORK 0.92. CRITICAL_THINKING rests on 8 labels above 0.
- 106 of the 107 groups are 0 against evidence and one is two levels apart. B is still the more lenient annotator.

**Adjudication.** The queue held 81 groups in 66 CVs: 38 of the second sample, 23 training and 5 validation CVs of cvds-v1, and no test CVs. Separately, an AI assistant listed the 22 groups where both annotators agreed under v4 and an earlier person decision held another level; most were deliberate overrides that the v3 annotators had also disagreed with. The project owner decided the queue at `/admin/annotation` and changed three earlier decisions to follow v4:
- two test CVs: a listed AI nanodegree, FUTURE_OF_WORK 0 → 1; an ML course at a private IT school, FOUNDATION 0 → 1 and FUTURE_OF_WORK 0 → 1;
- one training CV: a self-study Data Scientist specialisation, FUTURE_OF_WORK 0 → 1, reversing a `correction` of 2026-12-06 under the coursework rule.

In all, 90 decisions were saved under v4 in 71 CVs: 86 `disagreement`, 3 `test_review` and 1 `correction`. 66 are Basic, 17 level 0, 6 Intermediate and 1 Advanced. The decision took B's level 63 times and A's 18 times; 5 match both annotators and 4 differ from both. Only 4 of the 90 carry a note. One decision, APPLICATION 1 for a brain-computer-interface prototype that decodes EEG to type text, was saved by an AI assistant at the owner's request, with a note recording the reading: decoding brain signals is a classification task, although the CV does not say ML.

**Gold labels.** All 394 Ready CVs are complete. The level-0 rate is 0.83 and the labels above 0 are 379 Basic, 92 Intermediate and 8 Advanced, with 2.29 spans per label. By group, Basic / Intermediate / Advanced: FOUNDATION 67 / 37 / 1, DATA 140 / 22 / 3, CRITICAL_THINKING 7 / 1 / 0, APPLICATION 100 / 30 / 3, ETHICS 0 / 0 / 0, TOOLS 11 / 2 / 0, FUTURE_OF_WORK 54 / 0 / 1. Two Advanced labels, a DATA and an APPLICATION label of the second sample, are the first that both annotators agreed on. On the 274 CVs of cvds-v1, v4 changed 45 gold labels, 31 up and 14 down, most of them in FUTURE_OF_WORK (18) and FOUNDATION (15).

## Splits cvds-v2 (2026-12-13)

The splits were built from the export of 2026-12-13, after the last decision, into the git-ignored `data/cv-private/cvds-v2/`, against the cvds-v1 lock:

```bash
python -m cv_analyzer.research.splits build data/cv-private/cvds-v2/export-2026-12-13.jsonl \
  --out data/cv-private/cvds-v2 --version cvds-v2 --eval-sources A,B \
  --not-in-test data/cv-private/djinni/pilot-20.json --lock data/cv-dataset/cvds-v1/test.lock.json
```

| Split | cvds-v1 | cvds-v2 | From the second sample |
| --- | --- | --- | --- |
| train | 195 | 299 | 104 |
| validation | 23 | 39 | 16 |
| test | 56 | 56 | 0 |

- No CV of cvds-v1 changed split. The test set is the locked one, with the same text hash, and `check` reports no problems. `manifest.json` and `test.lock.json` are in `data/cv-dataset/cvds-v2/`.
- Three test labels changed, the decisions above. The test labels above 0 are 31 Basic, 16 Intermediate and 4 Advanced.
- `iaa.py` and `eda.py` ran on the export (`data/cv-private/cvds-v2/reports/`). The shortcut candidates for level 0 are still the vocabulary of non-AI roles (`qa`, `ui`, `react`, `scrum`, `jira`). In DATA, a few words point to level 1, such as `azerbaijan` and `đức`, each in 7 CVs; they look like small-sample noise.

## Still to do

1. **Guide v4 and adjudication.**
   - Confirm guide v4, still marked as a draft. Its agreement figures are in-sample (see [Guide v4](#guide-v4-2026-12-13)). To measure it, annotate newly sampled profiles that gave no rule to any version; those CVs would also add training data.
   - An AI assistant drafted the 54 decisions from the full run, and they were saved unchanged. The project owner confirmed the four rules behind them that go beyond v3 on 2026-12-06, and they are in v4. Still to do: check the 11 close calls among the 54 drafted decisions (see [Full run](#full-run-2026-12-06)), and say in Chapter 3 and the datasheet how those decisions and the 11 corrections of agreed labels were made.
   - Check DATA on the product-analytics Data Science CV. It was Intermediate by agreement under v1 and has been Basic since v2, and no person has reviewed it.
   - Labels at levels 1–3: cvds-v2 has 379 Basic, 92 Intermediate and 8 Advanced labels. CRITICAL_THINKING has 8 above 0 and ETHICS none, so neither can be learned from these data; say so in Chapter 3 rather than loosen the guide. Source D could add examples to training only (item 5).
2. **Confirm with the supervisor** that public, partly translated profiles may replace real CVs as evaluation data, and how Chapter 3 states the limitation.
3. ~~**Quality review** of the 6 `too_short` profiles~~: all six excluded on 2026-12-07.
4. **Confirm with the supervisor:** the adjacent-level rule, and reporting LLM–LLM agreement for RQ1. Across the 254 CVs outside the pilot, the rule decided 37 groups and took A's level in 34 of them; it also turned all 5 proposed Advanced labels into Intermediate, and a person has since raised one of them, a DATA pipeline, to Advanced (see [Full run](#full-run-2026-12-06)). Sending adjacent disagreements to a person instead would add those 37 groups, in 27 CVs, 15 of which have no other disagreement for a person to decide.
5. **Source C and D:** job postings are optional (the Djinni dataset also has a job-description part). Generate source D with `synthetic_llm.py` if class balance needs it.
6. ~~**Review, lock and commit** the cvds-v1 manifest~~: done on 2026-12-12 (see [Test-set review and lock](#test-set-review-and-lock-2026-12-12)). The five labels that broke the indicator rule are fixed, `iaa.py` and `eda.py` have run on the final export, and the datasheet is filled in, except the institution, supervisor, funding and contact.
7. ~~**UI for the Annotator role**~~: not needed; only the project owner adjudicates (decided 2026-12-12).
8. ~~**Decision records**~~: since 2026-12-12 the export carries each decision's `note` and `guideline_version`. Seven pilot decisions of 2026-12-05 are still recorded under `cv-guide-v1`; they follow v3's indicator rule but were never re-saved. ~~Enforce v3's indicator rule~~: since 2026-12-12 `ValidateAdjudication` refuses a decision whose spans cite an indicator above its level (`indicator_above_level`) or none at its level (`indicator_at_level_required`). Eight decisions had broken it before then, and all were fixed. Three in the full run were re-saved: two cited an indicator above their level, and one had none at its level. Five in the test review were corrected on 2026-12-12: one cited an indicator above its level, and four had none at their level (see [Test-set review and lock](#test-set-review-and-lock-2026-12-12)).
9. **Commit the cvds-v2 manifest and lock** in `data/cv-dataset/cvds-v2/`, built on 2026-12-13 (see [Splits cvds-v2](#splits-cvds-v2-2026-12-13)).
