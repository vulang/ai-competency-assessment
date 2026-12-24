# Phase 8 — CV analysis in the system (serving and UI)

Status: **implemented on 2026-12-24; waiting for the project owner's acceptance and a CI run.** Thesis §2.15,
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

## Decisions to confirm

1. **Branch E is not served.** `cv-bundle-v1` was approved with Branch E as explainer, but holds neither the BIO weights
   nor the indicator matcher, and running them needs PyTorch and BGE-M3 in the service. Evidence comes from Tier 3
   quotes and Tier 0 rule sentences. On the 338 development CVs, 5 of 1,352 positive Tier 3 results had no quote of
   their own.
2. **`cv-bundle-v1.1` replaces `cv-bundle-v1`.** v1 has one abstention threshold (0.75, tuned for Tier 3). v1.1 adds each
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

## Checks

All on 2026-12-24, on the development machine (Apple silicon, Docker).

**Same answers as the research code.** The service was run on the 338 development CVs with the cached Tier 3 replies of
Phase 6. All levels were equal, and so were all 2,366 abstention decisions: coverage 94.25%, accuracy of the accepted
groups 96.46%. The locked test set was not used.

**Acceptance.** `verify-stack.sh` passed: a DOCX and a PDF went from upload through the queue to a seven-group profile
with evidence in the right places, with Tier 3 off and Tier 1 answering. No identifying value was found in analysis
tables or logs. `verify-schema.sh` passed, including the upgrade from Phase 4.

**Automated tests.** Backend: 100 passed, including a run against real PostgreSQL and RabbitMQ containers that covers
retries, lost messages, an abandoned job, abstention, audit, rollback and deletion. Frontend: 26 passed. Python: 206
passed, 2 skipped because the local Tesseract has no Vietnamese data. With that data, all 176 cv-analyzer tests pass.

**Processing time**

| Path | n | p50 | p95 | Measured |
|---|---|---|---|---|
| Tier 1 fallback, analysis only | 50 | 5 ms | 7 ms | compose stack, `cv-bundle-v1.1`, synthetic CVs one at a time |
| Tier 1 fallback, request to stored result | 50 | 15 ms | 23 ms | same run, including the queue |
| Tier 3, LLM call | 338 CVs | 13.6 s | 41.5 s | Phase 6 research run on OpenRouter, not this service |

The first request after a start also downloads and loads the bundle (0.3 s here). On these 50 synthetic CVs every profile
had at least one group in `NEEDS_REVIEW` with Tier 1, so without Tier 3 participants see many groups without a level.

**Not verified:** a live Tier 3 call through the service, because `CV_TIER3_API_KEY` is not set. The p50/p95 of the
running system, including Tier 3, are shown at `/admin/predictions` once it is.

## Fixed on the way

- Reprocessing a `Ready` CV from `/admin/cv` returned a server error, because `auto_inference_allowed` stayed true while
  the status changed to `Pending`, which a check constraint forbids.
- A CV with an emoji before an identifying detail ended as `Failed` (`invalid_analyzer_output`), and section text and
  annotation spans after an emoji were shifted. cv-analyzer counts code points, while C# and JavaScript count UTF-16 units.
  Stored offsets are code points. None of the 738 dataset CVs contains such characters, so existing labels are unaffected.
- `test_synthetic_corpus_meets_the_recall_target` failed on machines without Vietnamese OCR data. It is now skipped there,
  like the other OCR test, and still runs in CI.
