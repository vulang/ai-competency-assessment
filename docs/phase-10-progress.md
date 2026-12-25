# Phase 10 — Fairness, robustness, usability and thesis tables

Status: **in progress (2026-12-25).** The software is built, and the fairness and Tier 0 robustness results are in. The phase is
not complete: Tier 1 and Tier 3 robustness, the expert ratings, the usability answers and Table 3.9 have no data yet; see
[Open points](#open-points). Thesis §1.3.4, §1.6, §2.13, §3.1, §3.10–3.12.

## What was built

| Part | Where |
|---|---|
| Proxy and robustness analysis | `src/cv_analyzer/research/sensitivity.py`, `configs/sensitivity-cvds-v2.yaml` |
| Differences between background groups | `research/fairness.py`, `configs/fairness-cvds-v2.yaml` |
| Worksheet for rating the recommendations | `research/recommendation_review.py` |
| Thesis tables | `make thesis-tables`, `research/thesis_tables.py`, `configs/thesis-tables-cvds-v2.yaml` |
| Usability survey (SUS) | `/candidate/usability`, `/admin/usability`, table `usability_responses` |
| Operations: unreadable CVs and fallback rate | `/admin/predictions` |

All analyses use the 338 development CVs of cvds-v2. The locked test set was not read again.

## Differences between background groups

Run `20261225T093313Z-fairness-8829782a`, from the recorded predictions of Tiers 0–3 and Branch E. A group needs 30 CVs and 20 labels
above 0. The dataset has **no gender, graduation year or school of the author**, so these thesis attributes cannot be analysed.
The attributes used instead are years of experience, stated English level, language of the text and job family.

| Share of evidence missed (gold level above 0, predicted 0) | Tier 0 | Tier 1 | Tier 2 | Branch E | Tier 3 |
|---|---|---|---|---|---|
| Data and AI jobs (159 CVs, reference) | 0.13 | 0.17 | 0.10 | 0.14 | 0.04 |
| Other software jobs (84 CVs) | 0.29 | **0.80** | **0.68** | 0.26 | **0.13** |
| Business and design jobs (95 CVs) | 0.25 | **0.71** | **0.71** | 0.18 | 0.06 |
| 5 years of experience or more (153 CVs, reference) | 0.16 | 0.41 | 0.33 | 0.13 | 0.06 |
| Under 2 years (71 CVs) | 0.18 | **0.19** | **0.15** | 0.17 | 0.04 |

Bold: the 95% interval of the difference from the reference group excludes 0.

- **Tier 1 and Tier 2 learned the job family.** Outside data and AI jobs they miss about 70–80% of the evidence. Tier 1 is
  the tier that answers participants while Tier 3 is not enabled, so its level 0 says little for those jobs.
- **Tier 3 has the smallest gaps.** No difference by experience or language excludes 0. For other software jobs it misses 0.13 against 0.04.
- 46 of 147 intervals exclude 0, where about 7 are expected by chance; they are not corrected for multiple comparisons. Macro-F1 and MAE
  also depend on how much evidence a group has, so the error rates should be read first.
- A bias that the labels share with a model does not show here.

## Proxy and robustness, Tier 0

Run `20261225T093313Z-sensitivity-tier0-7cf9955d`. Each variant rewrites the CVs, and the levels are compared with those of the original text.

| Variant | CVs changed | Macro-F1, 5 groups (0.547 on the original text) | QWK (0.510) | Evidence lost |
|---|---|---|---|---|
| School names masked | 45 | −0.002 | −0.003 | 4.1% |
| School and organisation names masked | 64 | −0.002 | −0.003 | 3.1% |
| Typing errors in 2% of the words | 304 | +0.002 | −0.016 | 4.3% |
| Typing errors in 5% of the words | 331 | **−0.016** | +0.060 | 8.6% |
| Vietnamese without diacritics | 243 | **−0.084** | **−0.131** | 83.1% |
| Line breaks and headings lost | 338 | **−0.165** | **−0.369** | 91.9% |
| Sections in another order | 251 | 0 | 0 | 0% |

Bold: the paired 95% interval excludes 0. Evidence lost: cells above level 0 that fall to 0, among the changed CVs.

- **Names of schools and organisations are not a proxy for Tier 0.** Four cells change: two because "School" in a name is a cue of the
  lexicon, and two because the mask covered neighbouring words. This says nothing yet about Tiers 1 and 3.
- **Tier 0 fails on text without diacritics or without line structure.** Its cues are written with diacritics, and a CV without
  headings becomes one header section, which the rules do not count. Tier 0 is the last fallback, so a CV of this kind gets level 0
  for most groups.

Variation over seeds and repeated LLM runs is in Tables 3.4–3.6: SD of macro-F1 at most 0.01 for Tier 1, and the same
level in all three zero-shot runs for 94.1% of the cells.

## Usability survey

- The ten SUS statements in Vietnamese and English and an optional comment. An account answers once and can change or delete its answers.
- Only participants with an analysed CV or a completed test can answer.
- Staff see the scores, item means and comments without accounts. The CSV has no comments, because they may identify their author.
- **The Vietnamese statements are a translation made for this project, not a validated one.** The thesis should say so, or use a
  published translation.

## Thesis tables

`make thesis-tables` computes the metrics of all 43 recorded models again from their predictions and renders the tables again. All equal the
recorded ones. The output covers Tables 3.2 and 3.4–3.8, Appendix I (results per group, development and test) and the tables of
this phase. Table 3.8 comes from the stored results of its single evaluation, because the test set stays closed. `index.md`
names the run and commit of each table and lists those without data.

## Expert rating of recommendations

Phase 7 rated the evidence spans (40 of 48 accepted). For the recommendations, a worksheet has 42 items, six per group, from 42
different CVs. The serving code of `cv-bundle-v1.2` produced them from the recorded Tier 3 replies.

1. Open `data/cv-private/reviews/recommendations/worksheet.html` in a browser, rate each list and export the JSON.
2. Score it:

   ```bash
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.recommendation_review score \
     data/cv-private/reviews/recommendations <recommendation-review.json>
   ```

3. Set `runs.recommendations` in `configs/thesis-tables-cvds-v2.yaml` to that directory.

## Remaining robustness runs

**Tier 1** refits the 25 recorded folds, so it runs on the PC, with this branch, the CV files and the Phase 5 run directory:

```bash
PYTHONPATH=src python -m cv_analyzer.research.sensitivity \
  src/cv_analyzer/research/configs/sensitivity-cvds-v2.yaml --tier tier1
```

It reports how far the refitted models reproduce the recorded predictions, and adds models retrained on masked text.

**Tier 3** makes about 1,600 calls, about $2 at the Phase 6 price, and needs `CV_TIER3_API_KEY`:

```bash
PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.sensitivity \
  src/cv_analyzer/research/configs/sensitivity-cvds-v2.yaml --tier tier3
```

It sends only de-identified CVs and skips any in which a rewritten text looks like an identifier. Replies are cached. Afterwards
set `sensitivity_tier1` and `sensitivity_tier3` in the thesis-tables configuration to the new run directories.

## Checks

All on 2026-12-25, on the development machine (Apple silicon, Docker).

- **Backend:** 118 passed, including the survey against a real PostgreSQL container.
- **Python:** 428 passed, 4 skipped. **Frontend:** 44 passed, and lint and the production build pass.
- **`verify-schema.sh`** passed.
- **Compose acceptance** passed with freshly built images. The participant with two analysed CVs and a completed test answers the
  survey, and staff get the scores and a CSV without the comment.
- **Browser:** on such a stack with synthetic data, the survey was answered, corrected and deleted in both languages, and the two staff
  pages show the figures.

## Open points

- **Table 3.9 and the SUS score need participants.** The study has none so far. Without them, the thesis has to present both as a
  demonstration.
- The Tier 1 and Tier 3 robustness runs and the expert ratings, as described above.
- **The institution detector of `pp-v1` has errors:** 47 of the 121 stored spans start inside a Vietnamese word, and some cover
  neighbouring words. The analysis trims them. A fix in `preprocessing/institutions.py` needs a new preprocessing version.
- The thesis text (§3.10–3.13, the conclusion, Appendices F and I, Table 3.1) and the release tag `thesis-v1.0` follow once the numbers
  are complete.
