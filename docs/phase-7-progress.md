# Phase 7 — Evidence Branch E, Ensemble, Calibration, Abstention & Model Bundle

Status: **code implemented & verified on Mac (2026-12-22); ready for RTX 5070 Ti PC run of Branch E.**

The locked test set (`test.jsonl`, 56 CVs) remains **closed**. All development, threshold tuning, calibration,
abstention, and error analysis run strictly out-of-fold on the 338 development CVs of `cvds-v2` using the exact
same 5-fold × 5-seed splits (`fold_sha256: 21509117f180`) as Phases 5–6. After the PC Branch E run, expert
review of the evidence worksheet, and final owner approval of the packaged model bundle (`cv-bundle-v1`), the
locked test set will be opened once at the end of Phase 7 for final Table 3.8.

## Decisions (confirmed by project owner on 2026-12-22)

1. **Step 1 BIO labels (`B-EVIDENCE / I-EVIDENCE / O`):** Because the 992 gold spans of `cvds-v2` are clause/sentence
   evidence spans tagged with behavior indicator codes (without 5-way `SKILL/TOOL/METHOD/ACTION/OUTCOME` sub-labels),
   Step 1 trains a binary BIO token classifier (`O`, `B-EVIDENCE`, `I-EVIDENCE`) directly on the 992 gold spans using
   `vinai/phobert-base` and compares `FacebookAI/xlm-roberta-base`. The deterministic `cv-lexicon-v1` rules supply
   both hybrid candidate spans and 5-way semantic cue-type metadata (`SKILL/TOOL/METHOD/ACTION/OUTCOME`).
2. **Compute host for Branch E neural models:** Full 5-fold × 5-seed BIO fine-tuning + `BAAI/bge-m3`,
   `intfloat/multilingual-e5-base`, `bkai-foundation-models/vietnamese-bi-encoder`, and `BAAI/bge-reranker-v2-m3`
   runs on the Ubuntu PC with the RTX 5070 Ti (16 GB), following the Phase 6 workflow.
3. **Expert evidence acceptance rate (Table 3.7):** `branch_e.py` generates a stratified random HTML worksheet
   (`evidence-review-worksheet.html`, 48 evidence items across groups/levels) for qualitative grading inside
   Phase 7, and `branch_e score-review` computes the exact acceptance rate with a 95% Wilson CI.
4. **Locked test set timing:** Keep `test.jsonl` closed throughout development, ensemble/threshold selection, and
   model bundle packaging. Open `test.jsonl` once only after owner sign-off on the final configuration to fill
   final Table 3.8 (reporting Tier 3 both with and without the 3 prompt-example test CVs per the 2026-12-20 decision).

## Key implementation details

- **Zero extra runtime dependencies:**
  - Bi-encoders and Cross-encoders are loaded directly via `transformers` (`AutoModel`,
    `AutoModelForSequenceClassification`), avoiding `sentence-transformers`.
  - Qdrant indexing/search (`QdrantIndicatorStore`) talks directly to Qdrant's REST API via `httpx`, avoiding
    `qdrant-client`, with an exact `MemoryIndicatorStore` parity backend for fast offline research and CI tests.
  - Reliability diagrams render directly to clean standalone SVG without requiring `matplotlib`.
- **Encoder-scale-invariant threshold tuning:** Because `vietnamese-bi-encoder` (~0.15–0.35 cosine), `bge-m3`
  (~0.40–0.65), `multilingual-e5-base` (~0.75–0.90), and `bge-reranker-v2-m3` operate on different numeric ranges,
  Branch E searches quantile-based threshold candidates strictly inside each training fold (`threshold_quantiles`),
  with separate `indicator_language` (`vi` for `vietnamese-bi-encoder`, `bilingual` for multilingual models).
- **Unweighted ordinal stacking:** `ensemble.py` trains pooled 3-threshold cumulative logistic stackers strictly
  inside each outer fold with `class_weight=None` (testing `class_weight="balanced"` on `cvds-v2` inflated severe
  errors due to extreme rarity of Level 2–3 cells). Both `ensemble-offline` (no LLM, fallback path) and
  `ensemble-full` (with Tier 3) are evaluated alongside `tier3-evidence-gated`.
- **Two-condition abstention (§2.11):** Abstains when `calibrated_confidence < tau` **OR** `level >= 1` with zero
  valid aligned evidence spans, routing abstained cells to `NEEDS_REVIEW` (never forcing Basic). `tau` is selected
  strictly OOF on training folds.

## What changed

- `src/cv_analyzer/research/indicators.py`: indicator catalog (`cv-v1`, 63 bilingual indicators), `BiEncoder`,
  `CrossEncoder`, `MemoryIndicatorStore`, `QdrantIndicatorStore` (REST), `match_spans`, `infer_levels` (with
  list-section anti-shortcut penalties, diversity bonus, and distance-ordered `missing_indicators`).
- `src/cv_analyzer/research/branch_e.py` & `configs/branch-e-cvds-v2.yaml`: PhoBERT/XLM-R BIO token classifier
  with exact Vietnamese `underthesea` offset alignment, rule+BIO span merging, 5-fold × 5-seed OOF runner with
  fold-level `--resume`, Step 2 gold-span indicator retrieval metrics, Table 3.7 report, stratified HTML expert
  review worksheet, `score-review` CLI, and `sync-qdrant` CLI.
- `src/cv_analyzer/research/calibration.py`: OOF temperature scaling (confidence-level and multiclass), ECE/MCE/Brier/NLL,
  and dependency-free SVG reliability diagrams.
- `src/cv_analyzer/research/ensemble.py` & `configs/ensemble-cvds-v2.yaml`: OOF ordinal cumulative stacking
  (`ensemble-offline`, `ensemble-full`), evidence-gated Tier 3, OOF calibration, two-condition abstention & OOF τ
  selection, Coverage–Accuracy curves, and Table 3.8 (Markdown + LaTeX).
- `src/cv_analyzer/research/error_analysis.py`: automated §3.8 error categorization (`|pred - gold| >= 2`,
  `0 → Intermediate/Advanced`, `0 → Basic`, keyword-list shortcut errors, missed evidence).
- `src/cv_analyzer/bundle.py` & `src/cv_analyzer/research/package_bundle.py`: versioned inference model bundle
  format (`bundle.json` + SHA-256 checksums + credential guard) packaging Tier 3 settings, full-dev fallback
  Tier 1 `logreg-cumulative`, Tier 0 lexicon, framework, Branch E indicator embeddings, calibrator temperatures `T`,
  and abstention threshold `τ` for Phase 8.
- Tests: `test_cv_branch_e.py`, `test_cv_ensemble.py`, `test_cv_bundle.py` (12 new tests, all passing; 197/197
  Python tests passing; `ruff check` clean).

## Preliminary OOF results on 338 development CVs (before PC Branch E run)

Verified locally on Mac against the Phase 5–6 canonical runs (strictly OOF, `fold_sha256: 21509117f180`):

| Model | Macro-F1 (7g / 5g) | QWK | MAE | ECE (before → after, T) | OOF τ | Coverage | Selective Acc | Selective FER |
|---|---|---|---|---|---|---|---|---|
| `tier0` | 0.53 / 0.55 | 0.51 | 0.14 | 0.0745 → 0.0570 (0.64) | 0.60 | 87.4% | 92.46% | 2.88% |
| `logreg-cumulative` | 0.57 / 0.50 | 0.38 | 0.14 | 0.2226 → 0.2242 (1.03) | 0.50 | 86.5% | 91.35% | 1.18% |
| `xlmr-coral` | 0.52 / 0.44 | 0.32 | 0.26 | 0.0453 → 0.0199 (1.36) | 0.60 | 83.0% | 82.19% | 9.55% |
| `tier3-zero_shot` | 0.73 / 0.69 | 0.83 | 0.06 | 0.0525 → 0.0152 (0.61) | 0.75 | 95.3% | 96.23% | 0.81% |
| `ensemble-offline` (T0+T1+T2) | **0.61 / 0.56** | 0.46 | **0.11** | 0.0076 → **0.0070** (0.97) | 0.80 | 77.8% | 96.74% | **0.26%** |
| `ensemble-full` (OOF stack) | **0.75 / 0.70** | 0.81 | **0.05** | 0.0080 → **0.0072** (0.94) | 0.65 | 96.5% | 96.10% | 1.85% |
| `tier3-evidence-gated` | 0.73 / 0.69 | **0.83** | 0.06 | 0.0525 → 0.0152 (0.61) | 0.75 | 95.4% | 96.22% | **0.81%** |

---

## Running Branch E on the RTX 5070 Ti PC

Commands marked **Mac** run on the Mac; all others run on the Ubuntu PC (`100.122.134.62`).

### 1. Push and update the PC clone

**Mac:**

```bash
git push -u origin phase-7-evidence-ensemble
```

**PC:**

```bash
cd ~/ai-competency-assessment
git fetch origin && git switch phase-7-evidence-ensemble && git pull --ff-only
source .venv/bin/activate
```

Ensure `data/cv-private/cvds-v2/{train,val}.jsonl` are on the PC (copy from Mac if deleted after Phase 6; **never copy `test.jsonl`**):

```bash
# Mac (only if needed):
rsync -av data/cv-private/cvds-v2/train.jsonl data/cv-private/cvds-v2/val.jsonl \
  <user>@100.122.134.62:~/ai-competency-assessment/data/cv-private/cvds-v2/
```

### 2. Pre-download Branch E bi-encoders and cross-encoder

PhoBERT (`vinai/phobert-base`) and XLM-R (`FacebookAI/xlm-roberta-base`) are already cached from Phase 6.
Download the semantic matching models once:

```bash
hf download BAAI/bge-m3 --include "*.json" "*.model" "*.safetensors" "*.txt"
hf download intfloat/multilingual-e5-base --include "*.json" "*.model" "*.safetensors" "*.txt"
hf download bkai-foundation-models/vietnamese-bi-encoder --include "*.json" "*.bpe" "*.txt" "*.bin" "*.safetensors"
hf download BAAI/bge-reranker-v2-m3 --include "*.json" "*.model" "*.safetensors" "*.txt"
```

Verify the GPU is free (`nvidia-smi` should show < 1 GB used; stop `llama-server` if running).

### 3. Smoke test on the PC (~3–5 minutes)

```bash
cd ~/ai-competency-assessment && source .venv/bin/activate
python - <<'PY'
import yaml
c = yaml.safe_load(open("src/cv_analyzer/research/configs/branch-e-cvds-v2.yaml", encoding="utf-8"))
c["evaluation"].update(folds=2, seeds=[11], bootstrap=50)
c["branch_e"]["bio"]["training"]["epochs"] = 2
c["branch_e"]["variants"] = {k: c["branch_e"]["variants"][k] for k in ("rule-bge-m3-rerank", "hybrid-phobert-bge-m3-rerank", "hybrid-xlmr-bge-m3-rerank")}
c["output"] = "/tmp/branch-e-smoke/runs"
c["mlflow"] = None
yaml.safe_dump(c, open("/tmp/branch-e-smoke.yaml", "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
PY
PYTHONPATH=src python -m cv_analyzer.research.branch_e /tmp/branch-e-smoke.yaml --limit 60
```

### 4. Full Branch E run on the PC (~30–60 minutes)

Trains 2 BIO encoders (`phobert`, `xlmr`) × 25 folds = **50 fine-tunes** (each saved under `folds/` for `--resume`),
evaluates all 3 bi-encoders + `bge-reranker-v2-m3` on the 992 gold spans, runs all 7 variants, and generates
`table-3-7.md`, `details.md`, `predictions.jsonl`, `indicator-embeddings.npz`, and `evidence-review-worksheet.html`:

```bash
tmux new -s branch_e
cd ~/ai-competency-assessment && source .venv/bin/activate
export PYTHONPATH=src PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
python -m cv_analyzer.research.branch_e src/cv_analyzer/research/configs/branch-e-cvds-v2.yaml \
  2>&1 | tee -a ~/branch-e-$(date +%Y%m%d-%H%M).log
```

If interrupted, resume without retraining finished folds:

```bash
PYTHONPATH=src PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
  python -m cv_analyzer.research.branch_e src/cv_analyzer/research/configs/branch-e-cvds-v2.yaml \
  --resume data/cv-private/runs/<run> 2>&1 | tee -a ~/branch-e-resume.log
```

To rerun Step 2–3 (e.g. after updating span length filters or supervised indicator matching) while reusing the
50 already-trained BIO folds from a previous run (~1–2 minutes on the RTX 5070 Ti):

```bash
PYTHONPATH=src PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
  python -m cv_analyzer.research.branch_e src/cv_analyzer/research/configs/branch-e-cvds-v2.yaml \
  --reuse-bio-from data/cv-private/runs/20261222T095358Z-47de9a51 \
  2>&1 | tee -a ~/branch-e-step2-$(date +%Y%m%d-%H%M).log
```

### 5. Copy results back to the Mac

**Mac:**

```bash
rsync -av <user>@100.122.134.62:~/ai-competency-assessment/data/cv-private/runs/<branch_e_run> data/cv-private/runs/
```

---

## Completing Phase 7 on the Mac after the PC run

1. **Expert evidence grading (Table 3.7):**
   Open `data/cv-private/runs/<branch_e_run>/evidence-review-worksheet.html` in a browser, grade the 48 sampled
   evidence items, export `evidence-review.json`, and run:
   ```bash
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.branch_e score-review \
     data/cv-private/runs/<branch_e_run> ~/Downloads/evidence-review.json
   ```
2. **Final OOF ensemble, calibration, abstention, and error analysis:**
   Set `runs.branch_e: data/cv-private/runs/<branch_e_run>` in `src/cv_analyzer/research/configs/ensemble-cvds-v2.yaml`, then run:
   ```bash
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.ensemble src/cv_analyzer/research/configs/ensemble-cvds-v2.yaml
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.error_analysis data/cv-private/runs/<ensemble_run>
   ```
3. **Sync indicator embeddings to Qdrant (optional, when Docker stack is up):**
   ```bash
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.branch_e sync-qdrant \
     src/cv_analyzer/research/configs/branch-e-cvds-v2.yaml --qdrant-url http://127.0.0.1:6333
   ```
4. **Package versioned model bundle (`cv-bundle-v1`) for Phase 8:**
   ```bash
   PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.package_bundle \
     --version cv-bundle-v1 \
     --ensemble-run data/cv-private/runs/<ensemble_run> \
     --branch-e-run data/cv-private/runs/<branch_e_run> \
     --out data/cv-private/bundles/cv-bundle-v1
   ```
5. **Owner review & single-open test set evaluation:**
   Once the owner approves `cv-bundle-v1` and the dev-set results, open `test.jsonl` (56 CVs) once for final
   Table 3.8 and update thesis §3.7–§3.8.
