# Phase 5 — Evaluation harness, Tier 0 and Tier 1

Status: **complete on 2026-12-13.** The harness, Tier 0, Tier 1 and their explanations run with one command on
the locked cvds-v2 manifest, and the run is under [First run](#first-run-2026-12-13). Both completion criteria
are met: one command produces Table 3.4, and the results vary by at most 0.02 over five seeds. The project
owner accepted the decisions below and thesis §3.4 in v8.5 on 2026-12-13. All four
[CI jobs](https://github.com/vulang/ai-competency-assessment/actions/runs/49126145084) passed for commit
`e13779d` of PR #8.

## Decisions

- **The locked test set stays closed.** cvds-v2 has 394 labelled CVs, inside the 150 ≤ N < 400 band of the
  sample-size gate (thesis §2.14), which asks for repeated stratified k-fold with mean, standard deviation and
  intervals for differences. Tier 0 and Tier 1 are therefore evaluated on the 338 development CVs (train +
  validation); `research/eval/data.py` never reads `test.jsonl`. The test set is opened once, for the final
  comparison of all tiers.
- **Repeated stratified group k-fold.** 5 folds × 5 seeds. Folds keep each leak group of the manifest
  (pseudonym, origin, near-duplicate cluster) together, and are stratified on each CV's highest level, so the
  rare Intermediate and Advanced CVs spread across folds. Tier 1 chooses min_df, max_df and C by an inner
  3-fold CV inside each outer fold (nested CV); the selection score is the macro-F1 of the learnable groups.
- **Learnable groups.** CRITICAL_THINKING has 5 labels above 0 in the development set and ETHICS none, so they
  cannot be learned (Phase 4, carried forward item 4). Macro-F1 over the seven groups is still reported, as
  Table 3.4 asks, but a group whose labels and predictions are all 0 scores 1.0 under it; `macro_f1_learnable`
  averages FOUNDATION, DATA, APPLICATION, TOOLS and FUTURE_OF_WORK and is the score models are chosen on.
- **Metric conventions** (`research/eval/metrics.py`): macro-F1 per group over the levels present in its labels
  or predictions; QWK undefined when both are the same constant, and skipped in averages; level-0 precision,
  recall and F1, and the false-evidence rate (label 0 predicted ≥ Basic), pool all CV × group cells.
  Intervals are percentile bootstrap over documents (1,000 resamples); one resample is applied to every
  repeat and every model, so differences between models are paired.
- **Tier 0 is a new lexicon, `cv-lexicon-v1`.** The Phase 1 dictionary `ai_tools_v1` lists six tools and
  three phrases; it stays for the EDA. `data/dictionary/cv-lexicon-v1.yaml` holds cue lists (action verbs, AI
  terms, named methods, evaluation, integration, data work, data quality, AI tools, checks on AI output,
  ethics, courses, competitions, teaching, scope); `research/tier0.py` holds the rules that follow guide v4.
  The lexicon was written from the guide, the framework and the gold spans of the **train split only**;
  details.md reports Tier 0 on the 39 validation CVs separately as its out-of-sample check.
- **Rare levels are handled the same way for every Tier 1 model.** A level with fewer than 3 training
  examples joins the level below (softmax); a cumulative threshold with fewer than 3 examples on either side
  becomes a constant. A calibrated SVM needs that many for its calibration folds.
- **XGBoost sees the 2,000 n-grams with the highest chi²** against its labels, chosen on its training data.
  With every n-gram (about 100,000 features), one outer fold took more than nine minutes.
- **SHAP without the SHAP library.** For TF-IDF + Logistic Regression, the SHAP value of a feature under
  feature independence is coef × (x − mean), which `research/explain.py` computes directly.
- **YAML configuration and MLflow.** One YAML file per run configuration (`research/configs/`); Hydra is not
  needed. Each run writes its directory and an MLflow run (SQLite store) under the git-ignored
  `data/cv-private/`, because explanations quote CV text.
- **Confidence is uncalibrated.** Tier 0 confidence is a fixed heuristic and Tier 1 confidence is the
  probability of the predicted level; the coverage–accuracy curves use them as they are. Calibration and
  abstention are Phase 7.

## What changed

- `research/eval/`: `metrics.py` (the §2.13 metrics, coverage–accuracy, bootstrap and paired differences),
  `folds.py` (repeated stratified group k-fold), `data.py` (the development set of a manifest, with every
  text checked against its hash).
- `research/tier0.py` and `data/dictionary/cv-lexicon-v1.yaml`: Tier 0. Every hit carries its section,
  sentence offsets and cues; Advanced needs a scope cue in the same sentence.
- `research/tier1.py`: TF-IDF (word 1–2-grams and character 3–5-grams) with Logistic Regression (L2), Linear
  SVM (sigmoid-calibrated) and XGBoost (depth 3, early stopping), each in softmax and cumulative encodings,
  class-weighted, with nested CV.
- `research/explain.py`: the n-grams that weigh most for P(level ≥ Basic) per group, linear SHAP for the most
  confident true and false positives, and proxy flags (job-title words from the header, section headings,
  institution names, de-identification placeholders).
- `research/baselines.py`: the one command. It writes Table 3.4 (Markdown and LaTeX), details.md,
  results.json, predictions.jsonl, explanations.json, config.yaml and environment.json (library versions,
  hardware, git commit) and logs to MLflow.
- `requirements-dev.txt`: scikit-learn, xgboost and mlflow, for research only.
- Tests: `tests/test_cv_baselines.py` (metrics against scikit-learn, conventions, folds, hash check, Tier 0
  guide examples, Tier 1 encodings for every model, proxy flags).
- Thesis v8.5 (`docs/Luanvan_v8_5_CV_Test_SongSong.docx`): §3.4 reports this run, Table 3.4 with both encodings
  of each model, learnable macro-F1 next to the seven-group figure, Tier 0's partly in-sample score and the
  validation-split comparison, the explanations and proxy checks. §2.7 and the §2.13 metric list match what was
  run.

## How to run

```bash
PYTHONPATH=src python -m cv_analyzer.research.baselines src/cv_analyzer/research/configs/baselines-cvds-v2.yaml
```

It needs `data/cv-private/cvds-v2/{train,val}.jsonl` from `splits build` (Phase 4). The run directory is
printed at the end.

## First run (2026-12-13)

Run `20261213T121810Z-62ba118a` (in `data/cv-private/runs/` and MLflow experiment `tier0-1`): 338 development
CVs, 5 folds × seeds 11, 23, 37, 41, 53; Tier 1 took 6 minutes on 11 Apple-silicon cores (36 GB, macOS 26.7,
Python 3.12.11, scikit-learn 1.10.0, XGBoost 3.4.1), at commit `6242a9e` with a clean tree. An earlier run of
the same code before it was committed gave identical tables.

Table 3.4 (mean ± SD over the five repeats, 95% bootstrap CI over documents):

| Mô hình | Macro-F1 | QWK | MAE | F1 mức 0 | Ghi chú |
|---|---|---|---|---|---|
| Từ điển + luật | 0.53 ± 0.00 (0.50–0.64) | 0.51 ± 0.00 (0.44–0.63) | 0.14 ± 0.00 (0.13–0.16) | 0.93 ± 0.00 (0.92–0.94) |  |
| TF-IDF + Logistic Regression | 0.57 ± 0.01 (0.55–0.62) | 0.36 ± 0.01 (0.32–0.39) | 0.15 ± 0.01 (0.13–0.17) | 0.93 ± 0.00 (0.93–0.94) | softmax 4 lớp |
| TF-IDF + Logistic Regression | 0.57 ± 0.01 (0.56–0.63) | 0.38 ± 0.01 (0.34–0.42) | 0.14 ± 0.01 (0.13–0.16) | 0.94 ± 0.00 (0.93–0.95) | tích lũy 3 ngưỡng |
| TF-IDF + Linear SVM | 0.56 ± 0.01 (0.54–0.61) | 0.35 ± 0.01 (0.31–0.39) | 0.14 ± 0.00 (0.12–0.16) | 0.94 ± 0.00 (0.93–0.95) | softmax 4 lớp |
| TF-IDF + Linear SVM | 0.57 ± 0.01 (0.55–0.62) | 0.38 ± 0.01 (0.34–0.41) | 0.14 ± 0.00 (0.12–0.15) | 0.94 ± 0.00 (0.93–0.95) | tích lũy 3 ngưỡng |
| TF-IDF + XGBoost | 0.54 ± 0.01 (0.53–0.59) | 0.31 ± 0.02 (0.27–0.35) | 0.16 ± 0.01 (0.15–0.18) | 0.93 ± 0.00 (0.92–0.94) | softmax 4 lớp |
| TF-IDF + XGBoost | 0.55 ± 0.01 (0.54–0.60) | 0.34 ± 0.00 (0.30–0.37) | 0.15 ± 0.00 (0.14–0.17) | 0.93 ± 0.00 (0.92–0.94) | tích lũy 3 ngưỡng |

What it shows:

- **The seven-group macro-F1 misleads here.** Tier 1 predicts 0 everywhere for ETHICS and so scores 1.0 on
  it, while Tier 0's two false ETHICS hits give it 0.33. On the five learnable groups the order reverses:
  Tier 0 0.55, the best Tier 1 model (Logistic Regression, cumulative) 0.50. Chapter 3 should report
  `macro_f1_learnable` beside the seven-group figure.
- **Tier 0 is ahead on the cross-validated figures, but partly in-sample.** Its QWK is 0.51 against 0.38 at
  best for Tier 1 (paired difference −0.25 to −0.06), but its lexicon was written from the 299 train CVs. On
  the 39 validation CVs, which it never saw, Tier 0 has learnable macro-F1 0.51 and QWK 0.52, and Logistic
  Regression (cumulative) 0.58 and 0.48: no clear winner on 39 CVs.
- **Tier 1 is more cautious.** It calls evidence on 5–6% of level-0 cells, Tier 0 on 10% (paired difference
  −0.05 to −0.02 for Logistic Regression, cumulative). Its most confident half of cells is 98–99% exact,
  against 97% for Tier 0.
- **Cumulative beats softmax for every model on QWK**: the paired 95% intervals are 0.01–0.04 for all three.
  On learnable macro-F1 the gain is 0.00–0.03 and clear only for the SVM. **Linear models beat XGBoost**:
  Logistic Regression (cumulative) is ahead of both XGBoost variants on QWK (by 0.01–0.10) and learnable
  macro-F1 (by 0.01–0.06), and level with the cumulative SVM. Both XGBoost variants are below Tier 0 on
  learnable macro-F1.
- **Tier 1 does not learn TOOLS or CRITICAL_THINKING** (all predictions 0; 10 and 5 labels above 0), and no
  model gets Advanced right (8 labels). Intermediate F1 is 0.21 at best.
- **Stable across seeds:** the standard deviation over repeats is at most 0.02 for every metric.
- **What Tier 1 learns.** The n-grams that weigh most towards evidence name AI fields and objects ("machine
  learning", "mô hình", "data scientist", "nlp", "dữ liệu", "khóa học"), not actions; those towards level 0 are
  role vocabulary ("qa", "react", "developer", "quản lý", "product", "manager") and CV boilerplate ("kinh
  nghiệm", "kỹ năng"). This is the role shortcut of the EDA (thesis §3.3): the most confident false positives
  are CVs that talk about machine learning without an action the guide accepts. The place-based proxy check
  flags almost none of these words, because they occur in the text as well as in job titles; a stronger
  check, training without the header, belongs with the fairness analysis of Phase 10.
- **English vs Vietnamese, first vs second sample:** Tier 0 does better on English CVs (learnable macro-F1
  0.61 vs 0.54) and on the first sample; Tier 1 is level across samples. Details are in the run's details.md.

## Carried forward

None of these blocks Phase 5; they are open for the next phases or before submission.

1. **Tier 0 rules.** The lexicon is a first version. Changing it after seeing development-set results would
   make Tier 0's cross-validated score optimistic; a new version must be measured on CVs it was not written
   from, such as newly sampled profiles (Phase 4, carried forward item 1).
2. **Test set.** It stays closed until all tiers are ready for the final comparison (Phase 6–7).
3. **TOOLS and CRITICAL_THINKING** cannot be learned by Tier 1 from 10 and 5 labels. Source D
   (`synthetic_llm.py`, training only) could add examples if Phase 6 needs them.

### Closed

- ~~**Thesis §3.4**~~: written in v8.5 and accepted by the project owner on 2026-12-13, with the seven-row
  Table 3.4 and Logistic Regression with the cumulative encoding as Tier 1's representative in the overall
  comparison (§3.8).
