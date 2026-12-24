# Phase 7 — Evidence Branch E, Ensemble, Calibration, Abstention & Model Bundle

Status: **complete on 2026-12-24.** All completion criteria are met on the 338 development CVs of `cvds-v2`
(5-fold × 5-seed OOF, `fold_sha256: 21509117f180`), the expert qualitative evidence audit of 48 stratified
samples is complete (`83.3%` strict acceptance, `89.6%` lenient), the versioned inference bundle
`cv-bundle-v1` is packaged and SHA-256 verified, and the locked test set (`test.jsonl`, 56 CVs) was opened
**once** after owner approval for the final Table 3.8 comparison (reported both on all 56 test CVs and on
the 53 test CVs excluding the 3 Appendix G.3.3 prompt-example CVs). Thesis §3.7 and §3.8 are updated in
`docs/Luanvan_v8_12_CV_Test_SongSong.docx` and accepted by the project owner on 2026-12-24. All four
[CI jobs](https://github.com/vulang/ai-competency-assessment/actions/runs/51502543220) passed for commit
`8c77035` of PR #11.

## Decisions (confirmed by project owner)

1. **Step 1 BIO labels (`B-EVIDENCE / I-EVIDENCE / O`)** (2026-12-22): Train binary BIO token classifiers
   directly on the 992 gold spans of `cvds-v2` (`vinai/phobert-base` and `FacebookAI/xlm-roberta-base`),
   pairing them with `cv-lexicon-v1` rules (which supply hybrid candidates and 5-way `SKILL/TOOL/METHOD/ACTION/OUTCOME`
   cue metadata). After the first PC run (`20261222T095358Z-47de9a51`) showed 28–35% sub-clause BIO fragments
   (`< 20` chars) and showed that zero-shot `bge-reranker-v2-m3` halved gold-span retrieval (`R@1: 0.118 → 0.044`),
   the owner chose Option A: reuse the 50 trained BIO folds (`--reuse-bio-from`), enforce `min_span_chars=20, min_span_words=3`,
   and add an OOF supervised indicator matcher (`SupervisedIndicatorMatcher`, fit strictly inside each training fold).
2. **Compute host for Branch E & GPU test models** (2026-12-22): Ubuntu PC with RTX 5070 Ti (16 GB).
3. **Expert evidence acceptance evaluation** (2026-12-22): 48 stratified random samples graded by the project
   owner via `evidence-review-worksheet.html` and scored via `branch_e score-review`.
4. **Final bundle configuration & single-open test set** (2026-12-24): Owner approved `cv-bundle-v1` with
   `tier3-evidence-gated` as primary (`DeepSeek V4.1 Flash zero-shot`, `T = 0.61`, `τ = 0.75`, requiring ≥ 1 valid
   aligned span → `NEEDS_REVIEW`), fallback chain `tier3 → tier1 (logreg-cumulative, T = 1.03) → tier0 (cv-lexicon-v1, T = 0.64)`
   plus Branch E (`hybrid-xlmr-bge-m3-sup`) for span/indicator explanation, and approved opening `test.jsonl` once.

## Canonical runs

- **Branch E (first run, zero-shot reranker ablation, 50 BIO fine-tunes):** `data/cv-private/runs/20261222T095358Z-47de9a51`
- **Branch E (final run, reusing 50 BIO folds + OOF supervised BGE-M3 matcher + 48-item expert review):** `data/cv-private/runs/20261222T144333Z-1696282d`
- **OOF Ensemble, Calibration, Abstention & Error Analysis (338 dev CVs):** `data/cv-private/runs/20261223T013049Z-ab4c03c4`
- **Versioned Model Bundle (`cv-bundle-v1`):** `data/cv-private/bundles/cv-bundle-v1`
- **Locked Test Set Single-Open Evaluation (56 CVs & 53 clean CVs):** `data/cv-private/runs/test-eval-cvds-v2`

## Results — Branch E (Table 3.7)

Run `20261222T144333Z-1696282d` (`hybrid-xlmr-bge-m3-sup`, 338 dev CVs OOF) and locked test (`test-eval-cvds-v2`, 56 CVs):

- **Step 2 gold-span indicator retrieval (992 gold spans, OOF):**
  - `BAAI/bge-m3`: zero-shot `R@1 = 0.118, R@5 = 0.329, Group@1 = 0.394` → zero-shot `bge-reranker-v2-m3` `R@1 = 0.044` → **OOF supervised `R@1 = 0.472, R@3 = 0.713, R@5 = 0.777, MRR = 0.614, Group@1 = 0.677`**.
  - `intfloat/multilingual-e5-base`: zero-shot `0.081` → reranker `0.025` → OOF supervised `0.439`.
  - `bkai-foundation-models/vietnamese-bi-encoder`: zero-shot `0.068` → reranker `0.039` → OOF supervised `0.417`.

| Chỉ số (Bảng 3.7) | Tập phát triển OOF (n = 338) | Tập test khóa (n = 56) |
|---|---|---|
| Precision span | 0.40 | 0.45 |
| Recall span | 0.64 | 0.67 |
| F1 span | 0.49 | 0.54 |
| Tỷ lệ kết luận có ≥1 span | 100.0% (521/521) | 100.0% (66/66) |
| Macro-F1 suy mức từ nhánh E (7 nhóm / 5 nhóm học được) | 0.61 ± 0.01 / 0.55 ± 0.01 | 0.48 / 0.41 |
| Tỷ lệ bằng chứng được chuyên gia chấp nhận (n = 48) | **83.3%** (40/48; CI 95%: 70.4–91.3%; tính cả một phần: 89.6%, 43/48) | — |

- **Qualitative breakdown by span source (`n = 48`):** `both` (rule ∩ BIO) **95.8% accepted (23/24, 0 rejected)**; `rule`-only **75.0% (9/12)**; `bio`-only **66.7% (8/12)**. By group: `FOUNDATION` 11/11, `APPLICATION` 11/12 (+1 partial), `FUTURE_OF_WORK` 8/9 (+1 partial), `DATA` 9/14 (+1 partial, 4 rejected), `TOOLS` 1/2.

## Results — Locked Test Set Final Comparison (Table 3.8, n = 56)

All parameters, stackers, temperatures `T`, and abstention cutoffs `τ` were frozen from the 338-CV development runs before opening `test.jsonl`:

| Mô hình | Macro-F1 (7g / 5g) | QWK (CI 95%) | MAE | Coverage (frozen τ) | Selective Acc / FER | Thời gian/CV |
|---|---|---|---|---|---|---|
| Tầng 0 (Từ điển + luật) | 0.55 (0.51) | 0.46 (0.26–0.63) | 0.16 | 89.5% (0.60) | 93.16% / 0.31% | 1.1 ms |
| Tầng 1 (`logreg-cumulative`) | 0.47 (0.40) | 0.36 (0.21–0.52) | 0.15 | 93.4% (0.50) | 91.26% / 1.20% | 0.9 ms |
| Tầng 2 (`xlmr-coral`) | 0.47 (0.39) | 0.40 (0.27–0.50) | 0.17 | 87.0% (0.60) | 91.50% / 2.58% | 5.4 ms |
| Nhánh E (`hybrid-xlmr-bge-m3-sup`) | 0.48 (0.41) | 0.41 (0.23–0.58) | 0.16 | 83.9% (0.85) | 95.74% / 0.00% | 758 ms |
| **Tầng 3** (`zero_shot` + kiểm chứng & abstention) | **0.64 (0.62)** | **0.61 (0.47–0.85)** | **0.08** | **97.0% (0.75)** | **94.39% / 0.69%** | 11.06 s |
| Ensemble không LLM (T0+1+2+E) | 0.51 (0.45) | 0.48 (0.30–0.69) | 0.11 | 86.0% (0.80) | **95.55% / 0.00%** | 766 ms |
| Ensemble đầy đủ (OOF stack) | 0.55 (0.51) | 0.56 (0.45–0.75) | 0.09 | 97.5% (0.65) | 93.81% / 0.89% | 11.83 s |

- **Paired bootstrap 95% CIs vs Tier 0 (`n = 56`):** `tier3-evidence-gated` excludes zero on every summary metric: `macro_f1 +0.035..+0.186`, `macro_f1_learnable +0.052..+0.226`, `qwk +0.066..+0.361`, `mae -0.108..-0.040`, `false_evidence_rate -0.091..-0.019`.
- **Sensitivity excluding the 3 prompt-example test CVs (`n = 53`, Appendix G.3.3):** `tier3-evidence-gated` scores `Macro-F1 0.63 (0.60)`, `QWK 0.60`, `MAE 0.08` — essentially unchanged; `ensemble-offline` improves to `QWK 0.53`, `MAE 0.09`.
- **Tier 3 operations on locked test (168 calls, 100% DeepInfra fp8):** `json_valid_first = 99.4%`, `json_valid = 100.0%`, `stability_all_repeats = 96.9%`, `hallucinated_quote_rate = 0.0%` (0/179 quotes), `unsupported_level_rate = 0.0%`, cost `$0.00078/CV`, latency `p50 = 7.22 s`, `p95 = 26.16 s`.
- **Error analysis (392 test cells):** `tier3-evidence-gated` has 26.0 total errors, **0.0** errors of `0 → Intermediate/Advanced`, 1.0 keyword-shortcut error, and 6.0 severe errors (`|pred - gold| >= 2`, mostly under-predicting the 4 Advanced labels present in 2 test CVs). `ensemble-offline` has **0.0** `0 → Interm/Adv` and **0.0** shortcut errors.
- **Why `tier3-evidence-gated` beats `ensemble-full` as primary:** Stacking over weaker tiers (`T0/T1/T2/E`) overfit dev slightly and degraded test MAE (`+0.001..+0.019` paired CI vs Tier 3) and Macro-F1 (`0.55` vs `0.64`). `cv-bundle-v1` therefore deploys `tier3-evidence-gated` as primary and keeps `tier1`/`tier0` + Branch E as the offline fallback and explainability layer.

## What changed

- `src/cv_analyzer/research/indicators.py`: indicator catalog, `BiEncoder`, `CrossEncoder`, `MemoryIndicatorStore`, `QdrantIndicatorStore` (REST), `filter_spans`, `SupervisedIndicatorMatcher`, `match_spans`, `infer_levels`.
- `src/cv_analyzer/research/branch_e.py` & `configs/branch-e-cvds-v2.yaml`: BIO span extractor, rule+BIO merging, `--reuse-bio-from`, `score-review`, `sync-qdrant`, autosaving review worksheet, Table 3.7.
- `src/cv_analyzer/research/calibration.py`: OOF temperature scaling, ECE/MCE/Brier/NLL, SVG reliability diagrams.
- `src/cv_analyzer/research/ensemble.py` & `configs/ensemble-cvds-v2.yaml`: OOF ordinal stacking, two-condition abstention, OOF τ selection, Table 3.8.
- `src/cv_analyzer/research/error_analysis.py`: §3.8 structured error categorization.
- `src/cv_analyzer/bundle.py` & `src/cv_analyzer/research/package_bundle.py`: SHA-256 verified `cv-bundle-v1` packager/loader.
- `src/cv_analyzer/research/eval_test.py`: single-open locked test evaluator (`mac-fast`, `tier3`, `gpu`, `finalize`).
- Tests: `test_cv_branch_e.py`, `test_cv_ensemble.py`, `test_cv_bundle.py`, `test_cv_eval_test.py`.
- Thesis `docs/Luanvan_v8_12_CV_Test_SongSong.docx`: §3.7 (Table 3.7), §3.8 (Table 3.8 on 56 locked test CVs + 53-CV sensitivity check, calibration, abstention, error analysis), and Chapter 3 intro note.
