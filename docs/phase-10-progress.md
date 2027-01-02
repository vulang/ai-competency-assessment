# Phase 10 — Fairness, robustness, usability and thesis tables

Status: **no participants; thesis scope narrowed (2027-01-02).** The software, the analyses, the generated tables and Appendices F, G, H, I
and J are done. The comparison of CV and test and the usability survey have no data, so the thesis presents them as a design with a functional
check. The recommendations have one rater; see [Open points](#open-points). Thesis §1.3.4, §1.6, §2.13, §3.1, §3.10–3.12.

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

## Proxy and robustness

Each variant rewrites the CVs, and the levels are compared with those of the original text.

| Tier | Run | Original text: macro-F1 (5 groups), QWK |
|---|---|---|
| 0 | `20261225T093313Z-sensitivity-tier0-7cf9955d` | 0.547, 0.510 |
| 1 | `20261225T153615Z-sensitivity-tier1-7cf9955d` | 0.501, 0.381 |
| 3 | `20261225T150735Z-sensitivity-tier3-7cf9955d` | 0.710, 0.854 |
| Branch E | `20261226T060338Z-sensitivity-branch_e-af990f7b` | 0.558, 0.452 |

Tier 1 refits the 25 recorded folds, and all its levels on the original text equal those of the Phase 5 run. Tier 3 made 1,575 calls
for $1.64, all with a valid reply. One CV was not sent, because its rewritten text contained something that looks like an identifier.

Branch E also refits its 25 recorded folds. 96.6% of its levels on the original text equal those of the Phase 7 run, which scored 0.553 and
0.449; the differences go in both directions, and the interval of the difference includes 0 for both metrics. Every variant is compared with the
original text under the same refitted models, so this variation is not part of the differences below.

Evidence lost: cells above level 0 that fall to 0, among the changed CVs. The last column is a second Tier 3 run on the original
text of the same CVs, so it shows how much the LLM changes without any rewriting.

| Variant | CVs changed | Tier 0 | Tier 1 | Branch E | Tier 3 | Tier 3, repeated without rewriting |
|---|---|---|---|---|---|---|
| School names masked | 45 | 4.1% | 3.0% | 2.5% | 2.1% | 4.3% |
| School and organisation names masked | 64 | 3.1% | 2.8% | 2.1% | 3.1% | 3.9% |
| Typing errors in 2% of the words | 304 | 4.3% | 0.6% | 4.0% | 3.7% | 5.1% |
| Typing errors in 5% of the words | 331 | 8.6% | 1.3% | 8.1% | 6.0% | 5.3% |
| Vietnamese without diacritics | 243 | 83.1% | 42.7% | 69.1% | 5.3% | 4.0% |
| Line breaks and headings lost | 338 | 91.9% | 0% | 86.0% | 4.8% | 5.3% |
| Sections in another order | 251 | 0% | 0.1% | 0% | 6.2% | 5.4% |

Difference in macro-F1 (5 groups) and QWK from the original text, over all 338 CVs:

| Variant | Tier 0 | Tier 1 | Branch E | Tier 3 |
|---|---|---|---|---|
| School names masked | −0.002, −0.003 | **−0.003**, **−0.005** | −0.001, −0.002 | −0.018, −0.006 |
| School and organisation names masked | −0.002, −0.003 | **−0.003**, **−0.005** | −0.001, −0.002 | −0.007, +0.018 |
| Typing errors in 2% of the words | +0.002, −0.016 | +0.002, +0.001 | **−0.007**, **−0.008** | −0.090, −0.043 |
| Typing errors in 5% of the words | **−0.016**, +0.060 | −0.003, **−0.005** | −0.003, −0.006 | −0.003, −0.013 |
| Vietnamese without diacritics | **−0.084**, **−0.131** | **−0.031**, **−0.058** | **−0.076**, **−0.134** | −0.072, −0.037 |
| Line breaks and headings lost | **−0.165**, **−0.369** | 0, 0 | **−0.163**, **−0.281** | +0.004, −0.023 |
| Sections in another order | 0, 0 | 0, 0 | 0, 0 | −0.077, +0.003 |
| Original text, second run | — | — | — | −0.061, −0.006 |

Bold: the paired 95% interval excludes 0.

- **Names of schools and organisations have little or no effect.** For Tier 0, four cells change: two because "School" in a name is a cue of
  the lexicon, and two because the mask covered neighbouring words. For Tier 1 the effect is measurable but at most 0.005, and none is
  measurable when the model is also trained on masked text. For Tier 3 the change is no larger than between two runs on the same text.
  Only 45 and 64 CVs contain such names, so a small effect on Tier 3 could go unseen.
- **Tier 0 fails on text without diacritics or without line structure.** Its cues are written with diacritics, and a CV without
  headings becomes one header section, which the rules do not count. Tier 0 is the last fallback, so a CV of this kind gets level 0
  for most groups.
- **Tier 1 loses 43% of its evidence without diacritics,** but typing errors, layout and section order barely change it.
- **No rewriting has a measurable effect on Tier 3.** It changes 3.6–5.4% of the cells, against 3.8–6.3% between two runs on the original
  text of the same CVs. The macro-F1 of Tier 3 rests on a few CVs at the high levels: a second run alone moves it by −0.061, so
  differences of this size are not evidence of an effect.
- **Branch E has the two weaknesses of Tier 0.** It misses 84% of the gold evidence without line breaks and headings (15% on the original text of
  the same CVs) and 67% without diacritics (13%). Names, typing errors and section order cost it little.
- The causes were examined with the exported Branch E model on 30 CVs. That model was trained on these CVs, so this explains the losses but
  does not measure them.
  - Without line breaks: the model still finds the spans, but the whole CV becomes one header section, and Branch E gives little weight to
    spans in a header. With the same text labelled as an experience section, 5 of 76 cells above 0 are lost instead of 64.
  - Without diacritics: the span model finds 77 spans instead of 236. Correct section labels do not help.
- Tier 2 was not tested.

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
different CVs. The serving code of `cv-bundle-v1.3` produced them; Branch E gives the levels. The CVs are development CVs, which the models of the
bundle were fitted on. For CRITICAL_THINKING and ETHICS all six items start from level 0, because the bundle gives no higher level there.

1. Open `data/cv-private/reviews/recommendations-v1.3/worksheet.html` in a browser, rate each list and export the JSON.
2. Score it:

   ```bash
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.recommendation_review score \
     data/cv-private/reviews/recommendations-v1.3 <recommendation-review.json>
   ```

3. Set `runs.recommendations` in `configs/thesis-tables-cvds-v2.yaml` to that directory.

**Result (2027-01-02).** All 42 lists were rated "Hợp lý" (100%, Wilson 95% CI 91.6–100%): 27 of 27 at level 0 and 15 of 15 at level 1.
This does not show that the recommendations are good:

- The only rater is the thesis author, who also built the system. No list was rated lower, so nothing points to a weakness.
- The suggestions come from a fixed list of indicators, so the 42 items have only 16 different contents, and the 27 items at level 0 only
  seven. The ratings are not independent, and the interval is too narrow.

Against the gold labels, no list names an indicator that the labels already found in the same CV. All 27 groups at level 0 are also level 0
in the gold labels; 3 of the 15 groups at level 1 are level 0 there.

## Repeating the robustness runs

```bash
PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.sensitivity \
  src/cv_analyzer/research/configs/sensitivity-cvds-v2.yaml --tier tier0
```

- `--tier tier1` refits the 25 recorded folds and needs the Phase 5 run directory.
- `--tier branch_e` refits the 25 recorded folds of the Phase 7 run and needs that run directory and a CUDA GPU.
- `--tier tier3` needs `CV_TIER3_API_KEY`. It sends only de-identified CVs and caches the replies.

## Checks

On the development machine (Apple silicon, Docker). The test suites ran on 2027-01-02, the other checks on 2026-12-25.

- **Backend:** 119 passed, including the survey against a real PostgreSQL container.
- **Python:** 275 passed, 2 skipped. **Frontend:** 45 passed, and lint and the production build pass.
- **`verify-schema.sh`** passed.
- **Compose acceptance** passed with freshly built images. The participant with two analysed CVs and a completed test answers the
  survey, and staff get the scores and a CSV without the comment.
- **Browser:** on such a stack with synthetic data, the survey was answered, corrected and deleted in both languages, and the two staff
  pages show the figures.

## Open points

- **The comparison of CV and test and the SUS score need participants.** The study has none. Thesis v8.23 therefore narrows RQ4 and RQ5
  (§4.2 of the introduction), replaces Table 3.9 with the conditions for a validation study (§3.9) and draws no conclusion on usability (§3.11).
- A second, independent rater for the recommendations, as the result above shows.
- **The institution detector of `pp-v1` has errors:** 47 of the 121 stored spans start inside a Vietnamese word, and some cover
  neighbouring words. The analysis trims them. A fix in `preprocessing/institutions.py` needs a new preprocessing version.
- `docs/Luanvan_v8_23_CV_Test_SongSong.docx` is a draft for the owner's review: Branch E as the main method, the commercial LLM only as a
  reference (§3.6, details in Appendix K), the three improvement experiments with their negative results (§3.5, §3.7), `cv-bundle-v1.3` and its
  review threshold (§2.15, §3.11), fairness and robustness (§3.10), the research questions (§3.12), the conclusion, Appendices C and E–K and
  63 cited references. Appendices A, B and D are listed but not written, the funding and contact lines of Appendix G need the owner, and
  references [11], [17] and [61] need a check against the source. The release tag `thesis-v1.0` follows once these are complete.
