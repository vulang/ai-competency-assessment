# Phase 8 — CV analysis in the system (serving and UI)

Status: **complete on 2026-12-24.** The project owner accepted the phase and the decisions below. All four
[CI jobs](https://github.com/vulang/ai-competency-assessment/actions/runs/51583909805) passed for commit
`65f3d2c` of PR #12. A live Tier 3 call through the service is still untested (see [Checks](#checks)). Thesis §2.15,
§3.11, Appendix J.

## What was built

| Part | Where |
|---|---|
| `POST /analyze`, bundle loading, tier fallback | `src/cv_analyzer/serving/`, `src/cv_analyzer/app/main.py` |
| Publishing a bundle to MinIO | `python -m cv_analyzer.serving.publish <bundle directory>` |
| Queue, worker, retries | `backend/AiCompetency.Api/Services/CvAnalysisQueue.cs`, `CvPrediction.cs` |
| Model registry | `Services/CvModelRegistry.cs`, `Controllers/CvPredictionAdminController.cs` |
| Tables `cv_predictions`, `cv_model_bundles`, `cv_prediction_feedback` | migration `AddCvPredictions` |
| Participant's profile, evidence viewer, suggestions | `/candidate/cv/:id/profile` |
| Staff list, filters, corrected levels, model registry | `/admin/predictions` |

### Flow

1. A participant uploads a CV after consenting. Preprocessing de-identifies it (Phase 3).
2. If the CV is `Ready`, automatic inference is allowed and a bundle is active, the API stores a `Queued` row in
   `cv_predictions` and publishes its ID to the RabbitMQ queue `cv-analysis`. Messages carry no CV text.
3. A worker in the API process claims the row and sends the de-identified text to cv-analyzer with the version and
   SHA-256 of the bundle. It checks the answer against the framework and the text before storing it.
4. The participant's page polls the status every three seconds, then shows the profile.

The database row is the source of truth. A sweep publishes rows whose message was lost or could not be sent, retries
outages up to `Cv:Analysis:MaxAttempts`, and requeues rows abandoned by a stopped worker. One CV has at most one
unfinished prediction. A profile is shown only for the text it was made from, and deleting a CV or withdrawing consent
deletes its predictions.

### Fallback

The chain is `tier3 → tier1 → tier0`. Each attempt is stored with its error and time, and `fallback_reason` holds the
first error. Tier 3 is skipped when it has no key (`CV_TIER3_API_KEY`), when the text may not leave the system, or when
`CV_TIER3_BUDGET_SECONDS` (120) is used up.

### Showing uncertainty

- Level 0 reads "Không đủ bằng chứng" (insufficient evidence), with a note that this does not mean a lack of competency.
- `NEEDS_REVIEW` groups have no level in the participant's API response. Staff see the withheld level, the confidence
  and the reasons.
- Suggestions are the indicators of the next level that the CV does not show.

## Decisions (accepted by the project owner)

1. **`cv-bundle-v1.2` is the bundle to activate.** It is v1.1 plus the Branch E models, which the owner decided on
   2026-12-24 to keep in the served system; see [Branch E models](#branch-e-models).
2. **Thresholds per tier, since `cv-bundle-v1.1`.** v1 has one abstention threshold (0.75, tuned for Tier 3). v1.1 adds each
   tier's own frozen threshold from run `20261223T013049Z-ab4c03c4`, as used for Table 3.8: Tier 3 0.75, Tier 1 0.50,
   Tier 0 0.60. The models are the same.
3. **Fallback tiers also need an evidence sentence** for a level of 1–3. This is stricter than in Table 3.8.
4. **Participants' CVs use Tier 1 until PII recall is verified.** The Phase 4 rule for sending source A text to an LLM
   also guards Tier 3. While `Cv:Annotation:RequirePiiVerification` is on (the default) and no verification for `pp-v1`
   has passed, the text stays local and the result is marked as a fallback (`llm_not_allowed`).
5. **Consent text.** `consent-v1-draft` says that CVs that are not de-identified are never sent to third-party AI. It does
   not say that de-identified text is sent to an LLM provider. Add this before publishing a form for use with Tier 3.
6. **Bundles are not uploaded in the browser.** They contain a pickled model, which can run code when loaded, so
   publishing needs MinIO credentials. The registry pins the manifest's SHA-256, and a changed bundle is refused.

## Branch E models

Branch E (`hybrid-xlmr-bge-m3-sup`, thesis §2.10) explains the levels of the answering tier; it does not change them. Its
spans carry the indicator they support. Where it finds none for a group, the Tier 0 rule sentences are used, and so they
are for all groups when the models are missing or fail. Each run is recorded among the tier attempts as `branch_e`.

This order was chosen on the out-of-fold predictions of Phases 5 and 7 (338 development CVs, 5 repeats, Tier 1 levels):

| Evidence for Tier 1 levels | Coverage | Accuracy of accepted groups | Accepted groups with a level per repeat | Spans per group |
|---|---|---|---|---|
| Rule sentences | 85.7% | 92.3% | 67 | 3.4 |
| Branch E, else rule sentences | 86.0% | 92.0% | 74 | 3.8 |

With Tier 3 the choice changes no abstention.

`export_branch_e` repeats the fit that Phase 7 evaluated on the locked test set: same seed, early-stopping split and
threshold search, on the 338 development CVs. It does not read the test set and refuses to run without a CUDA GPU. On the
PC, with the environment and the CV files of [Phase 6](phase-6-progress.md) and the GPU free:

```bash
cd ~/ai-competency-assessment && source .venv/bin/activate
git fetch origin && git switch phase-8-cv-serving && git pull --ff-only
PYTHONPATH=src python -m cv_analyzer.research.export_branch_e --out data/cv-private/branch-e/v1 2>&1 | tee ~/branch-e-export.log
```

Then on the Mac:

```bash
rsync -av <user>@100.122.134.62:~/ai-competency-assessment/data/cv-private/branch-e/v1 data/cv-private/branch-e/
PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.package_bundle --version cv-bundle-v1.2 \
  --base-bundle data/cv-private/bundles/cv-bundle-v1.1 \
  --branch-e-export data/cv-private/branch-e/v1 --out data/cv-private/bundles/cv-bundle-v1.2
```

`--base-bundle` fits nothing: Tier 1 and all thresholds are copied from v1.1. The log shows whether the saved models give the same spans as the fitted ones (`Reload check`). The service image pins
the PyTorch and Transformers versions of the PC in `src/cv_analyzer/requirements-models.txt`; `branch-e.json` records
those of the export.

**Result (2026-12-24).** The export stopped at the same epoch as the Phase 7 model (2 of 6) with nearly the same level
thresholds (0.153 / 0.357 / 0.561, was 0.152 / 0.357 / 0.562), and its indicator embeddings equal those of Phase 7. On 100
random development CVs, `cv-bundle-v1.2` with Tier 1 gives the same levels and confidences as v1.1, 43 scored groups instead
of 39, and 451 of 455 evidence spans linked to an indicator. These CVs were used in the fit, so this is a check of the
software; the quality figures are those of Table 3.7.

The models take 1.6 GB on disk and the service up to 4.8 GB of memory, so it keeps one bundle in memory. The image grows
from 0.7 GB to 1.6 GB.

## Checks

All on 2026-12-24, on the development machine (Apple silicon, Docker).

**Same answers as the research code.** The service was run on the 338 development CVs with the cached Tier 3 replies of
Phase 6. All levels were equal, and so were all 2,366 abstention decisions: coverage 94.25%, accuracy of the accepted
groups 96.46%. The locked test set was not used.

**Acceptance.** `verify-stack.sh` passed: a DOCX and a PDF went from upload through the queue to a seven-group profile
with evidence in the right places, with Tier 3 off and Tier 1 answering. No identifying value was found in analysis
tables or logs. `verify-schema.sh` passed, including the upgrade from Phase 4.

**Automated tests.** Backend: 100 passed, including a run against real PostgreSQL and RabbitMQ containers that covers
retries, lost messages, an abandoned job, abstention, audit, rollback and deletion. Frontend: 26 passed. Python: 212
passed, 2 skipped because the local Tesseract has no Vietnamese data. With that data, all 182 cv-analyzer tests pass.

**Processing time**

| Path | n | p50 | p95 | Measured |
|---|---|---|---|---|
| Tier 1 fallback, analysis only | 50 | 5 ms | 7 ms | compose stack, `cv-bundle-v1.1`, synthetic CVs one at a time |
| Tier 1 fallback, request to stored result | 50 | 15 ms | 23 ms | same run, including the queue |
| Tier 1 with Branch E, analysis only | 20 | 1.6 s | 2.0 s | compose stack, `cv-bundle-v1.2`, synthetic CVs one at a time |
| Tier 1 with Branch E, request to stored result | 20 | 1.6 s | 2.0 s | same run, including the queue |
| Tier 3, LLM call | 338 CVs | 13.6 s | 41.4 s | Phase 6 research run on OpenRouter, not this service |

The first request after a start also downloads and loads the bundle (0.3 s for v1.1, 19 s for v1.2). On these 50 synthetic CVs every profile
had at least one group in `NEEDS_REVIEW` with Tier 1, so without Tier 3 participants see many groups without a level.

**Not verified:** a live Tier 3 call through the service, because `CV_TIER3_API_KEY` is not set. The p50/p95 of the
running system, including Tier 3, are shown at `/admin/predictions` once it is.

## Thesis

`docs/Luanvan_v8_14_CV_Test_SongSong.docx` is a draft for the owner's review: §2.15 (design), §3.11 (results of the CV path)
and Appendix J (screens, made from a synthetic CV). §2.10, §3.7 and G.3.7 describe the final Branch E, the in-memory
indicator matching and the single opening of the test set. In §3.11, the usability study and the comparison with the test profile
remain `[Cập nhật]`.

## Fixed on the way

- `/admin/predictions` showed `NaN s` instead of the time of each tier.
- Reprocessing a `Ready` CV from `/admin/cv` returned a server error, because `auto_inference_allowed` stayed true while
  the status changed to `Pending`, which a check constraint forbids.
- A CV with an emoji before an identifying detail ended as `Failed` (`invalid_analyzer_output`), and section text and
  annotation spans after an emoji were shifted. cv-analyzer counts code points, while C# and JavaScript count UTF-16 units.
  Stored offsets are code points. None of the 738 dataset CVs contains such characters, so existing labels are unaffected.
- `test_synthetic_corpus_meets_the_recall_target` failed on machines without Vietnamese OCR data. It is now skipped there,
  like the other OCR test, and still runs in CI.
