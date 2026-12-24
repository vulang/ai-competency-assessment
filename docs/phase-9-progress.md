# Phase 9 — Comparing CV and test profiles

Status: **complete on 2026-12-24.** The project owner accepted the phase and the decisions below. All four
[CI jobs](https://github.com/vulang/ai-competency-assessment/actions/runs/51598211467) passed for commit
`1ac6357` of PR #13. Table 3.9 has no data yet; see [Open points](#open-points). Thesis §1.3.3, §2.12, §2.15, §3.9.

## What was built

| Part | Where |
|---|---|
| Comparison rule and cohort statistics | `backend/AiCompetency.Api/Services/IntegrationRules.cs` |
| Pairing of profiles, stored reports | `Services/IntegrationService.cs`, `Controllers/IntegrationController.cs` |
| Table `vault.integration_reports` | vault migration `AddIntegrationReports` |
| Participant's report: both profiles, states, advice | `/candidate/integration` |
| Staff page: agreement by group, matrix, cases, CSV of Table 3.9 | `/admin/integration` |

A participant's report pairs two results:

- **CV:** the newest finished analysis of the newest CV that has one for its current text.
- **Test:** the latest completed **standard form**. Other tests do not count, because the thesis compares CVs with the
  standard form.

A missing report is created when the participant opens the page or staff open the cohort page. A stored report never
changes; a new CV analysis or test gives a new one. The cohort page counts each participant once, with the current report.

## Rule `int-v1`

Both profiles use the levels of the shared framework: the CV level comes from the model bundle (0–3) and the test level
from `tl-v1` (1–3).

| State | Condition |
|---|---|
| `CV_NO_EVIDENCE` | CV level 0, any test level |
| `CONSISTENT` | CV level 1–3, and the levels differ by at most 1 |
| `CV_HIGHER` | CV level higher by 2 |
| `TEST_HIGHER` | Test level higher by 2 |
| none | The CV analysis abstained (`NEEDS_REVIEW`), or the test gave no level |

| Recommendation | When |
|---|---|
| Learn the missing indicators | Neither level is above Basic |
| Add evidence to the CV | Otherwise, for `TEST_HIGHER` and `CV_NO_EVIDENCE` |
| Practical assessment | `CV_HIGHER` |
| none | `CONSISTENT` with a level above Basic, or no state |

The project owner approved the threshold of 1 on 2026-12-24 (roadmap §8.2 item 5). Each report stores the rule version.
The rule is defined in code, so a change needs a new version there.

**Consequence of the threshold.** `CV_HIGHER` needs CV Advanced with test Basic, and `TEST_HIGHER` the reverse. The CV
models rarely predict Advanced (thesis §3.4–3.8), so few `CV_HIGHER` results are to be expected. The staff page therefore
also shows how often the levels are equal.

## Statistics

- **Spearman and Pearson** relate the CV level (0–3) to percent correct in the group, which is finer than the test level.
  They need three pairs and some variation. They are not given over all groups, where each participant would count seven times.
- **Same level** and **within one level** count only pairs with a CV level of 1–3, because the test has no level for
  insufficient evidence.
- **State shares** and the **matrix** (CV 0–3 × test 1–3) count all compared pairs. Pairs without a state are counted separately.
- Below 30 participants the page marks the figures as exploratory, as for the CTT analysis.

## Decisions (accepted by the project owner)

1. **Reports are in the vault schema, with a pseudonym instead of `user_id`.** The roadmap placed `user_id` and
   `cv_prediction_id` in one analysis table. That would link accounts to pseudonymous CVs outside the vault, which §2.4.3
   rules out. A test session leads to an account too, so the whole report is in the vault.
2. **Deletion.** A report is deleted with its CV, on withdrawal, and when the account link is removed after the retention period.
3. **Staff see cases by pseudonym only.** The test session is neither shown to them nor written to the audit log. Listing
   cases needs a purpose and is audited.
4. **No overall score** is computed anywhere (§1.3.3).

The draft consent form already covers this use: the CV is used "to compare with your test results if you take the test".

## Checks

All on 2026-12-24, on the development machine (Apple silicon, Docker).

- **Backend:** 111 passed. An integration test with real PostgreSQL and RabbitMQ containers covers missing profiles, both
  reports, repeated and simultaneous requests, staff access, a retaken test, deletion of a CV and withdrawal. The two
  correlations match SciPy on a small example.
- **Frontend:** 30 passed, and the lint check and the build pass.
- **`verify-schema.sh`** passed, including one report per pair and rule, and removal with the account link.
- **Compose acceptance** passed with freshly built API and UI images: the participant with two analysed CVs takes the standard
  test and gets the report, and staff get the figures, the cases and the CSV.
- **Browser:** both pages were opened on that stack. All four states, a group without a level and the switch to
  English display correctly.

`verify-stack.sh` clears the annotator and LLM settings of a local `infra/.env`, so an acceptance run never calls a real LLM.

## Open points

- **Table 3.9 and the answer to RQ4 need participants who have both a CV and a test.** There are none: the study has no
  consenting participants, and the public resumes belong to people who cannot take the test. The software is ready, but the
  table stays `[Cập nhật]` until such data exists or the thesis presents this part as a demonstration.
- The consent form must be completed and published before participants can upload CVs (Phase 8, decision 5).
- `docs/Luanvan_v8_15_CV_Test_SongSong.docx` is a draft for the owner's review: §2.12 (rule `int-v1`), §2.15 (design), §3.9
  (planned analysis and its limits) and §3.11 (checks with synthetic data).
