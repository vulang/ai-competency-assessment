# Phase 6 — Tier 2 (Transformer) and Tier 3 (LLM)

Status: **started on 2026-12-14.** Tier 3 is done: the full run on the 338 development CVs finished on
2026-12-16 and gives Table 3.6. The Tier 2 runner is written and tested; its full run is next, on the PC.

Completion criteria (roadmap): Tables 3.5 and 3.6, differences between tiers with confidence intervals, and a
model card for the best Tier 2 model.

## Decisions

Taken by the project owner on 2026-12-14:

- **Tier 3 uses a commercial API from a third vendor** (roadmap §8.2 item 2). The cvds-v2 gold labels come from
  annotator A (`gemini-4-hydrogen`) and annotator B (`qwen4-35b-a3b-q4kxl-ple-q8`), and `openai/gpt-4.1`
  translated the resumes. A Tier 3 model from Google, Alibaba (Qwen) or OpenAI would partly grade labels it
  helped make. The runner refuses any model recorded as an annotator of the dataset.
- **The Tier 3 model is DeepSeek V4.1 Flash**, the dated snapshot `deepseek/deepseek-v4.1-flash-1017`, through
  OpenRouter (chosen by the owner on 2026-12-14). Its Artificial Analysis intelligence index on OpenRouter is
  32, and it costs a few dollars for the full run; the dated snapshot does not change under the run. Every
  call goes to one provider at one precision, DeepInfra fp8 (`provider.order: [deepinfra/fp8]`, no fallback);
  each reply records the provider that served it, and details.md lists them. Alternatives considered: Claude
  Sonnet 5.5 and gpt-6.2-sol (stronger, $35–70; gpt-6.2-sol is an OpenAI model, like the translator),
  gpt-oss-120b and Gemma 4 (AA index 4; OpenAI and Google models), Nemotron 3 Ultra (AA index 12), and
  free tiers (Groq's 8,000 tokens per minute is less than one call; OpenRouter's free limits would stretch
  the run over days to weeks).
- **Tier 2 trains on the RTX 5070 Ti PC** (16 GB). The owner starts the runs there and copies the run
  directories back. The Qwen4 server must be stopped while Tier 2 trains, because both need the video memory.

Proposed here, for the owner to accept:

- **Same protocol as Phase 5.** The development set is cvds-v2 train + validation (338 CVs). Tier 2 uses repeated
  stratified group 5-fold with the same five seeds, so its folds are those of Tier 0–1, and its run records a
  hash of the fold assignment so the comparison can check this. The locked test set stays closed until the
  final comparison of all tiers, after Phase 7.
- **Sample-size gate.** N = 394 is in the 150 ≤ N < 400 band (thesis §2.14): fine-tune with regularization,
  repeated k-fold, mean ± SD and intervals for differences. A frozen-encoder run (head only) is kept as an
  ablation.
- **Tier 2 hyperparameters are fixed in advance**, not searched: nested CV of 25 fine-tunes per configuration
  would cost too much. Early stopping uses a group-held-out part of each training fold. The values are
  recorded in the configuration and in MLflow.
- **Encoders.** The main encoder is `vinai/phobert-base`, as in the roadmap and thesis §2.8, pinned to revision
  `ce23bbd` (confirmed by the owner on 2026-12-17). `vinai/phobert-base-v2` has more pre-training data, but its
  model page now gives the licence as AGPL-3.0, which would bind the Phase 7 service; `vinai/phobert-base` is
  MIT. Both PhoBERT repositories are gated on Hugging Face: the terms must be accepted on the model page and the
  machine logged in. BamiBERT (`Qualcomm-AI-Research/BamiBERT`, 2,048-token context, no word segmentation) was
  considered and not used: it is a 2026 preprint, and its Qualcomm Responsible AI Licence lists employment and
  education as high-risk uses that Qualcomm advises against.
  `FacebookAI/xlm-roberta-base` (MIT, revision `e73636d`) is the comparison, because 97 of the 338 CVs are in
  English. PhoBERT needs word-segmented input. The pipeline already uses underthesea
  (`word_tokenize`), so Tier 2 uses it too instead of VnCoreNLP's RDRSegmenter, which needs Java. This is an
  approximation of PhoBERT's pre-training segmentation, and the thesis will say so.
- **Long text.** Each section is encoded in windows of at most 256 tokens for PhoBERT and 512 for XLM-R, and the
  first-token vectors of a CV's windows are averaged. With XLM-R a CV has 3 section windows at the median and
  7 at most; keeping only the first 512 tokens would cut 35% of the CVs, and the first 256 tokens 65%. The
  ablations are section windows against consecutive windows over the whole text (thesis §2.8's sliding
  window) and against the head of the text.
- **Ordinal head.** Seven CORAL heads (one weight vector and three ordered biases per group) are rank-consistent
  by construction. A 4-class softmax head is the nominal ablation. No `coral-pytorch` dependency: the head
  is a few lines.
- **Rare levels, as in Tier 1.** A threshold with fewer than 3 training examples on either side is not learned
  and outputs the share of positives; for the softmax head such a level joins the level below.
- **Training.** AdamW, learning rate 2e-5 for the encoder and 1e-3 for the heads, weight decay 0.01, 10%
  warm-up then linear decay, 8 CVs per step, at most 20 epochs, bf16 on the GPU. A forward pass holds at most
  16,384 padded tokens: a step whose CVs have more is split and the gradients of the parts are summed, which
  gives the same update and keeps a batch of long CVs within 16 GB. Early stopping watches the
  loss on a stopping part (one of 7 group folds of the training fold) and keeps the best epoch after 4
  epochs without improvement. The frozen-encoder ablation trains the heads only, at 3e-3 for up to 60
  epochs. The learning curve trains the main configuration on 25, 50 and 75% of each training fold (whole
  group folds), seed 11 only.
- **Explanations.** Integrated Gradients on the input embeddings of the main configuration's seed-11 fold
  models, for the test CV with the highest gold level of each learnable group in each fold. The target is the
  group's expected level, the baseline puts the padding embedding at every content token, and attributions
  are summed per word. The target can jump sharply along the path from the baseline, so the number of steps
  starts at 32 and doubles (up to 512) until the attributions add up to the change in the target within 5%;
  each example records its steps and remaining gap, and one still outside 5% at 512 steps is marked
  `complete: false` and is not shown as an explanation. It is implemented directly (about 30 lines, with a
  completeness test) instead of through Captum, which would add a dependency for one function.
- **Imbalance.** The first pass uses per-threshold class weights, with "without class weights" as the
  ablation (thesis §3.5 asks for augmentation *or* class weights). Augmentation with source D synthetic CVs
  is left out unless the first results ask for it. It needs new annotated synthetic CVs.
- **Tier 3 prompt `tier3-v1`.** It has the rules and boundary rules of guide v4, as the annotators had, so
  Tier 3 is judged against the same standard as the gold labels. The output schema adds the fields of
  thesis §2.9: per group `level`, `confidence`, `rationale`, `rationale_span` (quotes with an indicator code)
  and `missing_indicators` (indicators of the next level up that the CV does not show). The prompt goes into
  Appendix E.
- **Few-shot examples come from the CV's own training folds** (the five folds of seed 11). Each set has one CV
  with no evidence, then the CVs that add the most new group × level pairs, all of at most 2,000 characters.
  No CV is its own example.
- **Stability.** Each mode runs 3 times at temperature 0.2, run r with seed 7 + r, so the runs can be repeated but
  are not copies of each other. "Độ ổn định" in Table 3.6 is the share of CV × group cells with the same
  level in all three runs. Pairwise agreement is in details.md.
- **Reasoning is capped at 8,000 tokens** (OpenRouter's `reasoning.max_tokens`), within an output limit of 16,000.
  Without the cap, 4 of the 60 spot-check replies spent all 16,000 tokens on reasoning and came back empty.
  The cap is part of the model configuration and is reported with Table 3.6.
- **Cost** is the cost OpenRouter reports with each reply, which includes cached-prompt discounts; the
  configured prices are used only when replies do not report it.
- **Invalid output.** One repair is asked for. A reply that is still invalid, a missing group or an invalid
  level counts as level 0 with confidence 0, and the JSON-valid rate reports it.
- **Hallucinated spans.** Every quote is looked up in the CV text with the Phase 4 aligner, which allows
  whitespace, case, quotation marks and "…" elisions. A quote that is not found is a hallucination: it is
  counted, and it is never used as evidence. details.md also reports levels 1–3 left without a found quote,
  and correct levels 1–3 whose quotes overlap no gold span ("right level, wrong rationale", thesis §3.6).

## What changed

- `research/tier3.py`: the prompt, few-shot selection, reply checks, a reply cache with retries, the run over
  zero-shot and few-shot × repeats, Table 3.6 and the operations report (valid JSON, stability, tokens, cost,
  latency, hallucinated quotes). Before the first call it refuses CVs that are not de-identified and models
  that annotated the dataset. Tier 0 is evaluated in the same run as the reference for the paired
  differences.
- `research/configs/tier3-cvds-v2.yaml`: the run configuration (DeepSeek V4.1 Flash on OpenRouter, DeepInfra
  fp8, `max_tokens` 16,000 because reasoning tokens count as output, reasoning capped at 8,000, 8 calls in
  parallel). The key comes from `CV_TIER3_API_KEY`
  and is never written to the run.
- `annotation/llm.py`: a profile can set `max_tokens` and extra request fields (`extra_body`, here OpenRouter's
  provider routing), and the provider named in a reply is returned with its usage. The annotators set neither,
  so their requests do not change.
- `research/baselines.py`: `details()` takes a title, and leaves out the parameters section when no model has
  tuned parameters.
- `research/tier2.py`: section, sliding and head-of-text windows, the encoder with CORAL or softmax heads, class
  weights, training with early stopping, Integrated Gradients, the run over variants × folds with resume,
  Table 3.5, the training and learning-curve report, and a draft model card for the best configuration.
- `research/configs/tier2-cvds-v2.yaml`: encoders, fixed hyperparameters, the seven Table 3.5 configurations and
  the learning curve.
- `research/eval/data.py`: `DevSet.subset()`, used by Tier 2 and Tier 3.
- `requirements-tier2.txt` (PyTorch and transformers) and a CI step that installs the CPU build of PyTorch so
  the Tier 2 tests run there.
- `src/conftest.py`: loads `cProfile` before the tests are collected. The ml_service tests put `src/ml_service`
  on `sys.path`, where its `profile` package hides the standard module that torch needs through `cProfile`,
  so the Tier 2 tests failed whenever they ran after the ml_service tests.
- Tests: `tests/test_cv_tier2.py` covers the windows, both heads and their rare-level rules, the loss, a
  fine-tune that learns a toy signal and repeats exactly, a run that predicts every CV once per fold and
  resumes without retraining, Integrated Gradients completeness, and word merging.
- Tests: `tests/test_cv_tier3.py` covers few-shot selection, quote checks and hallucination counts, repair
  and invalid cells, retries and the cache, refusal of unsafe CVs and annotator models before anything is
  sent, no CV shown as its own example, the operations figures, a seed per repeat, reported cost and provider,
  and extra request fields.

A dry run with a fake endpoint passed on the real data: all 338 development CVs pass the PII guard. The prompt
is about 32,000 characters zero-shot and 37,600 few-shot.

## How to run Tier 3

```bash
# CV_TIER3_API_KEY is an OpenRouter key (infra/.env already has one for translation, CV_TRANSLATE_API_KEY).
# 1. Spot-check on 10 CVs (60 calls), then read data/cv-private/runs/<run>/details.md:
CV_TIER3_API_KEY=... PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.tier3 \
  src/cv_analyzer/research/configs/tier3-cvds-v2.yaml --limit 10
# 2. Full run: 338 CVs × 2 modes × 3 runs = 2,028 calls. Cached replies are reused.
CV_TIER3_API_KEY=... PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.tier3 \
  src/cv_analyzer/research/configs/tier3-cvds-v2.yaml
```

If OpenRouter refuses the provider entry `deepinfra/fp8`, use `{only: [deepinfra], quantizations: [fp8],
allow_fallbacks: false}` instead. The replies are cached in `data/cv-private/tier3-cache/` because they quote
CV text.

**Cost estimate.** Each call sends about 10,700 input tokens zero-shot and 12,500 few-shot, and gets
roughly 600–1,000 output tokens back, more with reasoning. The full run is about 23 million input and 2–3
million output tokens: about $3 at DeepInfra's $0.098/$0.294 per million, less with cached prompts. The
`--limit 10` spot-check costs about 10 cents.

## Tier 3 spot-check (2026-12-15)

Run `20261214T154616Z-ecc57a78`: the first 10 development CVs, 60 calls, all served by DeepInfra (the provider
pin held). Ten CVs are far too few to compare tiers, and 9 of them are train CVs, which Tier 0's lexicon was
written from; the run checks the mechanics, not the scores.

| | Zero-shot | Few-shot |
|---|---|---|
| JSON valid, first reply / after one repair | 96.7% / 100% | 90.0% / 100% |
| Same level in all 3 runs | 91.4% | 90.0% |
| Input / output tokens per call | 10,735 / 5,614 | 13,333 / 7,664 |
| Cost per call (reported by OpenRouter) | $0.0018 | $0.0023 |
| Latency p50 / p95 | 26 s / 79 s | 39 s / 144 s |
| Hallucinated quotes | 0 of 88 | 0 of 92 |
| Right level 1–3, no quote overlapping a gold span | 3.6% | 6.5% |
| Learnable macro-F1 / QWK (10 CVs) | 0.77 / 0.84 | 0.76 / 0.81 |

- **All four invalid first replies were empty**: the model spent the whole 16,000-token limit on reasoning and
  returned no content. The repair request recovered each of them. Most of the output tokens are reasoning.
- The full run caps reasoning at 8,000 tokens and makes 8 calls in parallel. Its replies are new: the
  spot-check's cached replies were made under another configuration, so they are not reused.

## Tier 3 full run (2026-12-16)

Run `20261216T032953Z-89a9accf`: 338 development CVs × 2 modes × 3 runs = 2,028 calls, all served by DeepInfra.
It took 1 hour 43 minutes and cost $2.10 (as reported by OpenRouter). Tier 0 was scored in the same run as the
reference.

**Table 3.6**

| Cấu hình | Macro-F1 | QWK | JSON hợp lệ | Độ ổn định | Chi phí/CV |
|---|---|---|---|---|---|
| Zero-shot | 0.73 ± 0.04 (0.69–0.80) | 0.83 ± 0.03 (0.77–0.87) | 99.8% | 94.1% | $0.0010 |
| Few-shot | 0.73 ± 0.06 (0.71–0.82) | 0.84 ± 0.01 (0.77–0.88) | 100.0% | 94.5% | $0.0011 |

Mean ± SD over the 3 runs, 95% bootstrap interval over documents. Chi phí/CV is one CV labelled once.

| | Tier 0 | Zero-shot | Few-shot |
|---|---|---|---|
| Learnable macro-F1 | 0.55 | 0.69 | 0.69 |
| QWK | 0.51 | 0.83 | 0.84 |
| MAE | 0.14 | 0.06 | 0.06 |
| Level-0 F1 | 0.93 | 0.98 | 0.99 |
| False-evidence rate | 0.10 | 0.02 | 0.02 |
| Learnable macro-F1, validation split only (39 CVs) | 0.51 | 0.65 | 0.69 |

- **Tier 3 beats Tier 0 on every summary metric**, and every paired interval excludes zero: learnable macro-F1
  +0.08 to +0.22 (zero-shot) and +0.09 to +0.24 (few-shot), QWK +0.21 to +0.40 and +0.21 to +0.41. Tier 0's
  lexicon was written from the train split, so its scores on train CVs are partly in-sample; the validation
  split is the fairer comparison, and the gap holds there.
- **Few-shot adds nothing measurable.** Paired few-shot − zero-shot: learnable macro-F1 −0.05 to +0.07, QWK
  −0.02 to +0.03, MAE −0.009 to +0.004. Only level-0 F1 (+0.001 to +0.005) and the false-evidence rate (−0.010
  to −0.003) move, by very little. Few-shot costs about 10% more.
- **Where Tier 3 is weak.** Higher levels: F1 0.80–0.81 at Basic, 0.37–0.38 at Intermediate, 0.20–0.23 at
  Advanced (Advanced occurs only in Data and Application, twice each). By group, Tools (0.60 macro-F1) is
  lowest. Future of work is the one group where Tier 0 has the higher macro-F1 (0.92 against 0.85–0.86),
  though Tier 3 has the higher QWK.
- **Language.** Learnable macro-F1 is 0.77–0.80 on the 97 English CVs and 0.66–0.67 on the 240 Vietnamese
  ones; QWK is 0.83–0.86 against 0.83 and MAE is the same, so the gap is in exact levels on rare classes more
  than in ordering.
- **Evidence.** 9 of 1,713 quotes (0.5%) zero-shot and 7 of 1,633 (0.4%) few-shot were not found in the CV;
  0.4–0.5% of levels 1–3 have no found quote; 3.7–3.9% of correct levels 1–3 have no quote overlapping a gold
  span.
- **Confidence is informative.** At least 99.5% of the 70% of cells with the highest confidence are at the gold
  level; accuracy over all cells is 0.94–0.95.
- **Operations.** 2 of 2,028 first replies were invalid, both zero-shot; each used about 21,000–23,000 output
  tokens over its two attempts, so the first reply most likely ran into the 16,000-token limit. The repair
  fixed both. Output is 3,310 tokens per call on average (median 2,583), latency p50 14–15 s and p95 41–46 s.
  The reasoning cap is approximate: 110 of the other 2,026 replies used more than 8,000 output tokens, the
  largest 14,831.
- **Macro-F1 intervals are lopsided** (the mean sits near the low end) for every tier, Tier 0 included. Macro-F1
  averages over the levels present, so a resample that drops the few Advanced cells also drops a level that the
  models mostly miss. This is the Phase 5 method; the thesis should say so where it reports the intervals.

## Tier 2 smoke test (2026-12-16)

XLM-R on the first 60 development CVs, 2 folds, seed 11, 2 epochs, on this Mac's GPU (MPS): the CORAL model with
section windows, a softmax model on the head of the text, and the 50% learning-curve point. The run wrote every
output (table, details, model card, explanations, MLflow), and `--resume` finished it after a stop without
retraining the four folds already done. Its scores mean nothing at 2 epochs on 30 training CVs.

- With XLM-R a CV has 3 section windows at the median and 7 at most; none passes `max_windows`.
- A fold of the CORAL model took 100 s here (the first one also downloaded XLM-R); the head-of-text model,
  with one window per CV, 12–18 s.
- The first attempt ran out of GPU memory at the fifth fold: the MPS driver kept the memory of earlier folds.
  Each fold now frees it, and records the GPU memory it used.
- On MPS, which runs XLM-R in fp32, a fold used about 40 GB. That led to the 16,384-token limit per forward
  pass, so that a batch of long CVs also fits the PC's 16 GB in bf16.
- With 8 steps (the smoke configuration), most Integrated Gradients examples did not add up to the change in
  the target. A check on XLM-R showed the gradient agrees with finite differences, but the target jumps within
  a few hundredths of the path, which a coarse grid misses; hence the doubling of steps. In that check, with
  output weights scaled up 20× to make the target sharper, the gap only fell from 0.0073 at 32 steps to
  0.0048 at 512 (for a change of 0.0063), so some examples may stay incomplete; the full run will show how many.

## Plan

Tier 3:

- [x] Prompt and JSON schema with the four fields; Appendix E text.
- [x] Zero-shot and few-shot; examples only from training folds.
- [x] Repeated runs at low temperature; valid JSON, tokens, cost, latency.
- [x] Hallucinated-span check, reported separately.
- [x] Guard: only de-identified text is sent; a test checks that nothing is sent otherwise.
- [x] Choose the vendor and model: DeepSeek V4.1 Flash (1017) on OpenRouter, DeepInfra fp8.
- [x] Spot-check on 10 CVs.
- [x] Full run; Table 3.6.

Tier 2:

- [x] `research/tier2.py`: word segmentation, section windows, shared encoder, seven CORAL heads (softmax
  ablation), class weights, early stopping, same folds as Phase 5 with a fold hash; writes predictions in
  the format of `baselines.py`.
- [x] Configurations: PhoBERT-base main, XLM-R-base, ablations (softmax, head-of-text, sliding window, no class
  weights, frozen encoder); learning curve at 25/50/75/100% of each training fold (one seed).
- [x] Integrated Gradients for a few CVs per group; attention is not used as an explanation.
- [x] MLflow: checkpoint, seed, learning rate, batch size, epochs, early-stopping rule; draft model card.
- [x] Tests with a tiny random model; smoke test on this Mac with XLM-R on real CVs.
- [ ] Smoke test with PhoBERT (needs Hugging Face access).
- [ ] Full run on the PC; Table 3.5.
- [ ] Model card text for Appendix G.

Both:

- [ ] `research/compare.py`: read the run directories of Phase 5, Tier 2 and Tier 3; check that they use the
  same manifest, documents and folds; compute Table 3.5 and paired bootstrap differences between tiers.
- [ ] Thesis §3.5, §3.6, Appendix E, F (environment table), G.

## Running Tier 2 on the PC

1. Install Python 3.12 and create a virtual environment in a clone of the repository, on branch
   `phase-6-tier2-tier3`.
2. Install PyTorch built for CUDA 12.8 or later. The RTX 5070 Ti (Blackwell, sm_120) needs it, and older
   wheels do not run on it: `pip install torch --index-url https://download.pytorch.org/whl/cu128`.
3. `pip install -r requirements-dev.txt -r requirements-tier2.txt`.
4. Accept the terms on https://huggingface.co/vinai/phobert-base with a Hugging Face account, then
   `hf auth login` with a read token. The token stays in the user's Hugging Face cache, never in the repository.
5. Copy `data/cv-private/cvds-v2/` (train and validation JSONL) from the Mac. It holds the CV text of
   de-identified public resumes: keep it outside any synced or shared folder.
6. Stop the Qwen4 server (it needs the same video memory), then run:

```bash
PYTHONPATH=src python -m cv_analyzer.research.tier2 src/cv_analyzer/research/configs/tier2-cvds-v2.yaml
# If it stops, continue the same run; finished folds are kept:
PYTHONPATH=src python -m cv_analyzer.research.tier2 src/cv_analyzer/research/configs/tier2-cvds-v2.yaml \
  --resume data/cv-private/runs/<run>
```

7. Copy the run directory (`data/cv-private/runs/<run>`) back to the Mac.

The run trains 7 configurations × 25 folds plus 15 learning-curve folds: 190 fine-tunes.

## Open

1. **Acceptance of the proposed decisions above**, in particular fixed Tier 2 hyperparameters and no
   augmentation in the first pass.

## Known issue

`test_cv_pipeline.py::test_synthetic_corpus_meets_the_recall_target` fails on this Mac before and after these
changes: section sequence accuracy is 0.857 against the 0.9 target. CI passed for Phase 5, so this is likely
a difference in the local environment. Not investigated yet.
