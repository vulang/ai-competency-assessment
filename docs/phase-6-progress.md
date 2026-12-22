# Phase 6 — Tier 2 (Transformer) and Tier 3 (LLM)

Status: **complete on 2026-12-21.** All three completion criteria are met on the 338 development CVs of
cvds-v2, and the locked test set stays closed: Table 3.5 comes from the Tier 2 rerun of 2026-12-19, after the
first run of 2026-12-17 exposed the zero-bias defect; Table 3.6 comes from the Tier 3 run of 2026-12-16; the
differences between tiers carry paired bootstrap 95% intervals (`compare.py`); and the model card of
`xlmr-coral` is Appendix G.1. The project owner accepted the decisions below and thesis v8.6–v8.11 (§3.5, §3.6,
Appendices E, F and G, Table 3.1). All four [CI jobs](https://github.com/vulang/ai-competency-assessment/actions/runs/50772711276)
passed for commit `bdc31c0` of PR #10.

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
  recorded in the configuration and in MLflow. The project owner accepted the fixed values for the thesis on 2026-12-20.
- **No augmentation with synthetic CVs in Tier 2.** Class weights are the imbalance ablation; §3.5 states that
  augmentation was not tried. Accepted by the project owner on 2026-12-20.
- **Tier 3 on the test set is reported with and without the three test CVs** that are sources of examples in
  its prompt (Appendix G.3.3); the prompt stays as it is. Accepted by the project owner on 2026-12-20.
- **cvds-v2 stays as it is.** The three profiles of probably one person (G.3.2) are grouped in the next dataset
  version. Accepted by the project owner on 2026-12-20.
- **Zero-shot represents Tier 3** in the overall comparison (thesis §3.8): few-shot adds nothing measurable and
  costs more. Accepted by the project owner on 2026-12-20.
- **The thesis framing follows the results.** The abstract, §1.5, §1.5.3 and §2.8 no longer call Tier 2 the main
  model, and the Chapter 3 note lists §3.4–3.6 as reported. §1.5.6 and §2.9 no longer present the LLM as a
  comparison only: §2.9 names Tier 3 the recommended tier, with Tiers 0 and 1 as the fallback. The list of
  planned appendices stays. Accepted by the project owner on 2026-12-20.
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
- `research/eval/folds.py`: `fold_sha256()`, moved from `tier2.py` so the comparison can check folds without
  PyTorch.
- `research/compare.py`: reads finished run directories and evaluates the chosen models together, so one
  bootstrap over documents gives a paired interval for every pair; writes comparison.md (runs, models, and
  difference matrices for learnable macro-F1, QWK, MAE and false-evidence rate) and details.md. It refuses
  runs that evaluated another manifest, miss a development CV in any model or repeat, used other folds or
  seeds, recorded a fold hash that the folds computed now do not give, or whose Tier 0 levels differ.
- `research/configs/compare-cvds-v2.yaml` (the tiers) and `compare-tier2-cvds-v2.yaml` (the Tier 2 ablations
  against the main configuration).
- `research/leakage.py` and `configs/leakage-cvds-v2.yaml`: the checks of Appendix G.3. It reads the text of all
  394 CVs, the locked test set included, and drops every label as it reads; checks the splits and hashes;
  compares every pair of CVs by character 5-gram Jaccard, TF-IDF cosine and shared long sentences, on the text
  as used and on the de-identified English originals rebuilt from the Djinni parquet; traces each example of
  the Tier 3 prompt to its most similar CV sentences; and checks the Tier 3 few-shot examples against the folds.
- Thesis v8.6 (`docs/Luanvan_v8_6_CV_Test_SongSong.docx`): §3.5 reports the Tier 2 setup, the defect of the
  first run and its fix, Table 3.5 with learnable macro-F1 in place of the span column, the paired ablations,
  per-group and per-language results, the learning curve, Integrated Gradients and the model-card choice;
  §3.6 reports the Tier 3 setup, Table 3.6, paired differences with every tier, few-shot against zero-shot,
  weak levels and groups, quotes, confidence, operations, and what limits the figures (prompt examples from
  16 development and 3 test CVs, labels made by LLMs, possible pre-training exposure). It names zero-shot as
  Tier 3's representative in §3.8. Nothing else in the thesis changed.
- Thesis v8.7 (`docs/Luanvan_v8_7_CV_Test_SongSong.docx`): Appendix G in Vietnamese after the list of planned
  appendices: G.1 the model card of `xlmr-coral`, G.2 the datasheet of cvds-v2 (from
  [cv-datasheet.md](cv-datasheet.md), funding and contact left as "[Cập nhật]"), G.3 the leakage and duplicate
  checks, from [appendix-g-draft.md](appendix-g-draft.md). References [22] (Mitchell et al., model cards) and [23]
  (Gebru et al., datasheets) are added. Nothing else in the thesis changed.
- Thesis v8.8 (`docs/Luanvan_v8_8_CV_Test_SongSong.docx`): the abstract reports the tier results on the
  development set; §1.5, §1.5.3 and §2.8 no longer call Tier 2 the main model; the Chapter 3 note lists §3.4–3.6;
  §3.6 and G.3.3 say the test report *will* give Tier 3 with and without the three test CVs, and G.3.2 that the
  next dataset version *will* group the three profiles. Nothing else in the thesis changed.
- Thesis v8.9 (`docs/Luanvan_v8_9_CV_Test_SongSong.docx`): §1.5.6 ends with the LLM evaluated as a tier of its own,
  with lighter tiers kept as the fallback; §2.9 is titled "Tầng 3 – Mô hình ngôn ngữ lớn" and opens with Tier 3 as
  the best tier on the development set and the one Appendix G.1 recommends. Nothing else in the thesis changed.
- Thesis v8.10 (`docs/Luanvan_v8_10_CV_Test_SongSong.docx`): Appendix E before Appendix G. It gives, verbatim and
  generated from the code, the shared rules and boundary rules of guide v4, the Tier 3 route and JSON schema
  (`tier3-v1`) with a table of its fields and checks, the few-shot example format, the repair message and the call
  settings; the routes of `rubric-v4` and `evidence-v4` with the annotators' settings; and `translate-v1` with its
  four acceptance checks. The prompts stay in English, as sent. Nothing else in the thesis changed.
- Thesis v8.11 (`docs/Luanvan_v8_11_CV_Test_SongSong.docx`): Appendix F before Appendix G, with the two machines'
  environments, the runs and their commits (the Tier 3 and comparison runs used code committed right after them),
  every seed, and the settings of Tiers 0–3 with the seven Tier 2 configurations. The six "[Cập nhật]" cells of
  Table 3.1 in §3.1 are filled from the same records. Nothing else in the thesis changed.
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
- Tests: `tests/test_cv_compare.py` covers paired differences between runs with different numbers of repeats
  and each refusal (manifest, missing CV, seeds, fold hash, Tier 0 levels).
- Tests: `tests/test_cv_leakage.py` covers dropping labels, hash checks, the three similarity measures, pairs
  between test and development, tracing a paraphrased example, the prompt's examples, and a few-shot example
  from the test part of its own fold.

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

## Tier 2 first full run (2026-12-17): output biases started at zero

Run `20261217T142143Z-3b171c94` on the PC (RTX 5070 Ti, torch 2.11.0+cu128, transformers 5.27.1, commit
`0fce2f8`, clean tree): 190 fine-tunes in 1 hour 48 minutes, at most 9 GB of GPU memory, the Phase 5 folds
(same fold hash). **Its scores are not used for Table 3.5**: the output biases started at zero, a defect of
the runner, not a property of the models.

| Configuration | Macro-F1 learnable | QWK | MAE | Basic F1 |
|---|---|---|---|---|
| PhoBERT + section pooling (main) | 0.39 | 0.28 | 0.29 | 0.11 |
| Best Tier 2 configuration on each column | 0.43 | 0.30 | 0.19 | 0.27 |
| Tier 0 (same run) | 0.55 | 0.51 | 0.14 | 0.49 |

- **The defect.** The CORAL thresholds of a group share one score and differ only by their biases. The biases
  started at 0 and were trained at the head learning rate of 0.001, which moves them by about 0.2 over a
  fine-tune; in a DATA head they ended at −0.01 and −0.11, where the training prior is about −1.5 and −3.4.
  The thresholds stayed almost equal, so a cell with evidence was predicted Intermediate: of the 348 Basic
  cells the main model predicted 44 as Basic and 165 as Intermediate, and it predicted Intermediate 338 times
  for 76 gold cells. Every CORAL configuration shows it, with or without class weights, and with the frozen
  encoder; the softmax head less so (Basic F1 0.27).
- **The check.** On frozen XLM-R features, with the same folds, learning rate and number of steps, a CORAL head
  whose biases start at zero scores learnable macro-F1 0.32, QWK 0.21, MAE 0.54 and Basic F1 0.13; with
  biases that start at the training log-odds it scores 0.51, 0.35, 0.16 and 0.53, level with Tier 1, without
  fine-tuning the encoder.
- **The fix.** The output biases now start at the prior of the fitting part: the log-odds of each threshold
  for CORAL, the log share of each level for softmax (`Model.start_at`, tested). This is a correction, not
  tuning: the fixed hyperparameters, class weights and configurations do not change, and the thesis reports
  this run as the one that exposed the defect.
- **Open risk for the rerun.** On this Mac, the fixed runner with a frozen XLM-R encoder on 160 CVs (2 folds,
  about 70 fitting CVs each, head learning rate 0.003, 30 epochs) did not reach the head-only check: with
  class weights it predicted evidence in 36% of level-0 cells, without them it predicted nothing above 0 and
  was still improving at the last epoch. The head-only check standardised the features, which the runner
  does not, so a head on raw encoder features learns more slowly. The rerun on all 338 CVs, with fine-tuning,
  will show whether this matters; it is not a reason to change the fixed settings before that.
- **What the run shows that does not depend on the defect.** Early stopping ended before the last epoch in 188
  of 190 fine-tunes. CRITICAL_THINKING (5 labels above 0) and TOOLS (10) are not learned by any configuration;
  Tier 0 finds TOOLS with its lexicon. 21 of the 25 Integrated Gradients examples are complete; their top
  words mix AI terms ("Machine Learning") with job titles and punctuation ("Senior", ".", "-"), the role
  shortcut that Tier 1 also shows.

## Tier 2 full run (2026-12-19): Table 3.5

Run `20261219T033956Z-3b171c94` on the PC (commit `56b69be`, clean tree), with the configuration and folds of
the first run (same configuration hash and fold hash): 190 fine-tunes, 2.0 hours of training, at most 9.7 GB
of GPU memory (XLM-R). These are the Tier 2 results; `table-3-5.md` in the run is Table 3.5.

| Configuration | Macro-F1 (7 groups) | Macro-F1 learnable | QWK | MAE | False-evidence rate |
|---|---|---|---|---|---|
| PhoBERT + section pooling (main) | 0.52 | 0.43 | 0.29 | 0.27 | 0.18 |
| PhoBERT + softmax | 0.51 | 0.41 | 0.22 | 0.30 | 0.19 |
| PhoBERT, first 256 tokens | 0.50 | 0.41 | 0.25 | 0.29 | 0.20 |
| PhoBERT + sliding window | 0.52 | 0.43 | 0.27 | 0.26 | 0.17 |
| PhoBERT, no class weights | 0.52 | 0.44 | 0.29 | 0.16 | 0.04 |
| PhoBERT frozen + heads | 0.52 | 0.42 | 0.26 | 0.27 | 0.19 |
| XLM-R + section pooling | 0.52 | 0.44 | 0.32 | 0.26 | 0.16 |
| Tier 0 (same run) | 0.53 | 0.55 | 0.51 | 0.14 | 0.10 |

Means over the five repeats; standard deviations and 95% intervals are in `details.md` of the run.

- **The fix works.** In repeat 0 the main model predicts 142 of the 348 Basic cells as Basic (44 in the first
  run) and 110 as Intermediate (165). Basic F1 is 0.24–0.29 across configurations (0.11 for the main model in
  the first run); Tier 0 has 0.49. With class weights the models still predict Intermediate about three
  times too often (220 cells for 76 gold in the main model): the "Intermediate or above" threshold has 76
  positive cells, so its balanced weight is large.
- **Every configuration is below Tier 0** on learnable macro-F1 and QWK: the paired 95% intervals of the
  difference exclude zero for all of them (best case XLM-R, −0.14 to −0.05 and −0.30 to −0.12). Tier 1
  (Phase 5, best configuration) has QWK 0.38.
- **Ablations, paired against the main configuration** (`compare-tier2-cvds-v2.yaml`, run
  `20261219T081217Z-1cca5435`; QWK difference with 95% interval). The differences are small but several are
  clear: ordinal beats softmax (softmax −0.07, −0.10 to −0.05, and MAE +0.03); section windows beat the
  first 256 tokens (head −0.04, −0.07 to −0.02); consecutive windows are level with section windows (−0.02,
  −0.05 to 0.00); fine-tuning beats the frozen encoder (frozen −0.03, −0.06 to −0.00); XLM-R is ahead of
  PhoBERT (+0.03, +0.01 to +0.05). Without class weights QWK and learnable macro-F1 do not change, while
  MAE falls by 0.11 and the false-evidence rate by 0.13. On learnable macro-F1 only softmax (−0.01) and
  the first 256 tokens (−0.02) are clearly below the main configuration.
- **Where the gap is.** QWK per group, main model / XLM-R / Tier 0: Foundation 0.49 / 0.54 / 0.60, Data
  0.45 / 0.51 / 0.57, AI application 0.44 / 0.51 / 0.58, Future of work 0.36 / 0.39 / 0.84, Tools −0.00 /
  −0.02 / 0.70, Critical thinking 0.01 / −0.01 / 0.28. In the three large groups Tier 2 is a little behind;
  most of the gap is in the groups with too few labels to learn (Tools 10 cells above 0, Critical thinking 5)
  and in Future of work, which the lexicon covers well.
- **No class weights** is the one configuration level with Tier 0 on some measures: MAE 0.16 against 0.14
  (difference −0.00 to 0.04), the same level-0 F1 (0.93), and a lower false-evidence rate (0.04 against
  0.10; difference −0.07 to −0.03). It is cautious: it misses most Intermediate cells (Intermediate F1 0.13).
- **Encoders and language.** XLM-R is a little ahead of PhoBERT on QWK and false-evidence rate, level on
  learnable macro-F1 and MAE. By language, learnable macro-F1 / QWK:

  | Model | English CVs (97) | Vietnamese CVs (240) |
  |---|---|---|
  | PhoBERT, main | 0.47 / 0.27 | 0.42 / 0.30 |
  | XLM-R | 0.50 / 0.34 | 0.42 / 0.31 |
  | Tier 0 | 0.61 / 0.70 | 0.54 / 0.47 |

  Tier 2 is not weaker on English CVs, and XLM-R, which reads English natively, is not ahead of PhoBERT, so
  the English CVs are not what limits Tier 2. Translating them would not address the groups where the gap
  is, would need new gold labels or a new dataset version for every tier, and would move the data away from
  real Vietnamese CVs, which mix in English terms. The dataset stays as it is.
- **Frozen encoder.** The open risk from the first run did not occur: with all 338 CVs the frozen encoder
  scores 0.42 / 0.26, close to the main model, and stops early (24 epochs on average, at most 40 of 60).
- **Learning curve** (seed 11, learnable macro-F1 / QWK): 25% 0.30 / 0.07, 50% 0.38 / 0.20, 75% 0.45 / 0.30,
  100% 0.44 / 0.33. Macro-F1 levels off after 75% while QWK still rises a little; more labelled CVs would help
  somewhat, but nothing suggests they would close the gap to Tier 3 (QWK 0.83–0.84).
- **Early stopping** ended before the last epoch in all 190 fine-tunes (best epoch 10 of 14 on average for the
  main model).
- **Explanations.** 21 of the 25 Integrated Gradients examples are complete (steps: 32 for 13, 64 for 2, 128
  for 1, 256 for 3, 512 for 6), and 13 of the 25 predictions are correct. The top words are mostly job titles
  ("Machine Learning Engineer", "Data Scientist") and punctuation rather than evidence of skills: the model
  leans on the role, as Tier 1 does.
- **Model card.** The runner's rule, the highest learnable macro-F1 over Table 3.5, picks `xlmr-coral`
  (0.44). It ties with no class weights at two decimals and is within the interval of the main model; the
  thesis should say so.
- **QWK convention.** A group whose QWK is undefined is left out of the mean. Tier 2 predicts level 0 for
  every Ethics cell, so Ethics drops out of its mean; Tier 0 sometimes predicts Ethics evidence, so its
  Ethics QWK of 0.00 stays in (without it, Tier 0's QWK is 0.60). This is the Phase 5 method; it favours
  Tier 2, and the conclusion does not depend on it.
- **No further Tier 2 runs.** Choosing a configuration or retuning after these results would break the fixed
  hyperparameter protocol, and the gap lies mostly in groups with too few labels.

## Comparison of the tiers (2026-12-19)

Run `20261219T081127Z-b892a46b` of `research/compare.py` with `compare-cvds-v2.yaml`: Tier 0 and Logistic
Regression (cumulative, the best Tier 1 model) from Phase 5 run `20261213T121810Z-62ba118a`, the main
Tier 2 configuration and XLM-R (the model card's) from `20261219T033956Z-3b171c94`, and Tier 3 zero-shot and
few-shot from `20261216T032953Z-89a9accf`. 1,000 paired bootstrap resamples over the 338 development CVs.

The checks passed: the three runs evaluated the same manifest, every model has every development CV once
per repeat, the Tier 2 fold hash is the hash of the folds computed now, and Tier 0 gives the same levels in
all three runs. The Phase 5 and Tier 3 runs did not record a fold hash; their configurations name the same
folds and seeds, and all three ran scikit-learn 1.10.0. The Tier 3 run's environment records commit
`e37f670` with uncommitted changes: the runner was committed afterwards, in `7a9ff95`.

| Tier | Model | Macro-F1 learnable | QWK | MAE | False-evidence rate |
|---|---|---|---|---|---|
| 0 | Từ điển + luật | 0.55 | 0.51 | 0.14 | 0.10 |
| 1 | TF-IDF + Logistic Regression (tích lũy) | 0.50 | 0.38 | 0.14 | 0.06 |
| 2 | PhoBERT + section pooling | 0.43 | 0.29 | 0.27 | 0.18 |
| 2 | XLM-R + section pooling | 0.44 | 0.32 | 0.26 | 0.16 |
| 3 | DeepSeek V4.1 Flash zero-shot | 0.69 | 0.83 | 0.06 | 0.02 |
| 3 | DeepSeek V4.1 Flash few-shot | 0.69 | 0.84 | 0.06 | 0.02 |

Paired differences (mean, 95% interval):

| Difference | Macro-F1 learnable | QWK | MAE | False-evidence rate |
|---|---|---|---|---|
| Tier 1 − Tier 0 | −0.05 (−0.08 to +0.02) | −0.13 (−0.25 to −0.06) | −0.00 (−0.02 to +0.02) | −0.04 (−0.05 to −0.02) |
| Tier 2 (PhoBERT) − Tier 1 | −0.07 (−0.10 to −0.05) | −0.09 (−0.12 to −0.06) | +0.12 (+0.10 to +0.14) | +0.12 (+0.10 to +0.13) |
| Tier 2 (XLM-R) − Tier 1 | −0.07 (−0.09 to −0.04) | −0.06 (−0.09 to −0.03) | +0.12 (+0.10 to +0.14) | +0.10 (+0.08 to +0.12) |
| Tier 3 (zero-shot) − Tier 0 | +0.14 (+0.08 to +0.22) | +0.32 (+0.21 to +0.40) | −0.08 (−0.10 to −0.07) | −0.07 (−0.08 to −0.06) |
| Tier 3 (zero-shot) − Tier 1 | +0.19 (+0.11 to +0.25) | +0.45 (+0.38 to +0.50) | −0.08 (−0.10 to −0.07) | −0.03 (−0.05 to −0.02) |
| Tier 3 (zero-shot) − Tier 2 (XLM-R) | +0.25 (+0.19 to +0.31) | +0.51 (+0.44 to +0.56) | −0.20 (−0.23 to −0.18) | −0.14 (−0.16 to −0.12) |
| Tier 3 few-shot − zero-shot | +0.01 (−0.05 to +0.07) | +0.01 (−0.02 to +0.03) | −0.00 (−0.01 to +0.00) | −0.01 (−0.01 to −0.00) |

- **Tier 3 is ahead of every other tier on every measure**, by 0.32–0.55 QWK. Few-shot examples add nothing
  measurable except a slightly lower false-evidence rate.
- **Tier 2 is behind Tiers 0 and 1** on every measure; the order on QWK is Tier 3 > Tier 0 > Tier 1 > Tier 2,
  and every one of these steps is clear.
- **Tier 1 against Tier 0**: lower QWK but the same learnable macro-F1 and MAE, and fewer false claims of
  evidence (the Phase 5 result).
- **Tier 0 is partly in-sample**: its lexicon was written from the train split. On the 39 validation CVs
  (learnable macro-F1 / QWK) Tier 0 has 0.51 / 0.52, Tier 1 0.58 / 0.48, Tier 2 0.42 / 0.29 (PhoBERT) and
  0.45 / 0.33 (XLM-R), Tier 3 0.65 / 0.77 zero-shot and 0.69 / 0.80 few-shot. The order of Tiers 2 and 3
  holds there; Tiers 0 and 1 swap on macro-F1. 39 CVs are too few for paired intervals.
- These are development-set figures. The locked test set stays closed until the final comparison after
  Phase 7 (Table 3.8).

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
- [x] Smoke test with PhoBERT on the PC.
- [x] First full run on the PC; it exposed the zero-bias defect, now fixed.
- [x] Full run on the PC with the fix; Table 3.5.
- [x] Model card text for Appendix G: G.1 of [appendix-g-draft.md](appendix-g-draft.md), for `xlmr-coral`.
- [x] Leakage and duplicate checks for Appendix G.3 (`research/leakage.py`).

Both:

- [x] `research/compare.py`: read the run directories of Phase 5, Tier 2 and Tier 3; check that they use the
  same manifest, documents and folds; compute paired bootstrap differences between tiers.
- [x] Thesis §3.5 and §3.6 in v8.6 (`docs/Luanvan_v8_6_CV_Test_SongSong.docx`), accepted on 2026-12-21.
- [x] Thesis Appendix G in v8.7 (`docs/Luanvan_v8_7_CV_Test_SongSong.docx`), accepted on 2026-12-21.
- [x] Thesis framing aligned with the results in v8.8 and v8.9 (`docs/Luanvan_v8_9_CV_Test_SongSong.docx`).
- [x] Thesis Appendix E in v8.10 (`docs/Luanvan_v8_10_CV_Test_SongSong.docx`).
- [x] Thesis Appendix F and Table 3.1 in v8.11 (`docs/Luanvan_v8_11_CV_Test_SongSong.docx`).

## Running Tier 2 on the PC

The PC is the Ubuntu machine with the RTX 5070 Ti (16 GB) that serves annotator B, reached from the Mac at
`100.122.134.62`. Below, `<user>` is the login on the PC and `~/ai-competency-assessment` is the
clone there. Commands marked **Mac** run in the repository on the Mac; all others run on the PC.

### 1. Get the code onto the PC

The branch `phase-6-tier2-tier3` must be on GitHub first. **Mac:**

```bash
git push -u origin phase-6-tier2-tier3
```

On the PC, clone the repository the first time, or update an existing clone:

```bash
git clone https://github.com/vulang/ai-competency-assessment.git ~/ai-competency-assessment
cd ~/ai-competency-assessment
git fetch origin && git switch phase-6-tier2-tier3 && git pull --ff-only
```

Do not change files in this clone while the run is going: `--resume` refuses a configuration that differs
from the one the run started with.

### 2. Python environment

The code is tested on Python 3.12, as in CI. Ubuntu 26.04 ships a newer Python, so create the environment
with `uv`, which downloads 3.12:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh     # once; open a new shell afterwards
cd ~/ai-competency-assessment
uv venv .venv --python 3.12
source .venv/bin/activate
```

Install PyTorch built for CUDA 12.8 or later **first**. The RTX 5070 Ti (Blackwell, sm_120) needs it, and the
default wheels do not run on it. Then install the rest:

```bash
uv pip install torch --index-url https://download.pytorch.org/whl/cu128
uv pip install -r requirements-dev.txt -r requirements-tier2.txt
```

Check that PyTorch sees the card and can compute on it in bf16:

```bash
nvidia-smi       # the driver must report CUDA 12.8 or later
python -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.get_device_name(0), torch.cuda.get_device_capability(0)); x = torch.randn(256, 256, device='cuda', dtype=torch.bfloat16); print((x @ x).float().abs().mean().item())"
```

Expect `NVIDIA GeForce RTX 5070 Ti`, capability `(12, 0)` and a number, not an error such as
`no kernel image is available for execution on the device` (that means a wheel without sm_120).

### 3. Hugging Face access to PhoBERT

1. On https://huggingface.co/vinai/phobert-base, log in and accept the terms (approval is automatic).
2. Create a **read** token at https://huggingface.co/settings/tokens and log in on the PC:

   ```bash
   hf auth login        # paste the token; answer "n" to adding it as a git credential
   hf auth whoami
   ```

   The token is stored in `~/.cache/huggingface/`, never in the repository.
3. Download both encoders at the pinned revisions, which also proves the access works:

   ```bash
   hf download vinai/phobert-base --revision ce23bbd954438fd5299906435183a8f9c93d009a
   hf download FacebookAI/xlm-roberta-base --revision e73636d4f797dec63c3081bb6ed5c7b0bb3f2089 \
     --include "*.json" "*.model" "*.safetensors"
   ```

   A `403` or `GatedRepoError` for PhoBERT means the terms are not accepted for the account behind the token.

### 4. Copy the development CVs

The run reads only `train.jsonl` and `val.jsonl`. **Never copy `test.jsonl`**: the test set stays locked on the
Mac. The files hold the text of de-identified public resumes; keep them out of synced or shared folders.
**Mac:**

```bash
ssh <user>@100.122.134.62 'mkdir -p ~/ai-competency-assessment/data/cv-private/cvds-v2 && chmod 700 ~/ai-competency-assessment/data/cv-private'
rsync -av data/cv-private/cvds-v2/train.jsonl data/cv-private/cvds-v2/val.jsonl \
  <user>@100.122.134.62:~/ai-competency-assessment/data/cv-private/cvds-v2/
```

The manifest (`data/cv-dataset/cvds-v2/manifest.json`) and the Tier 0 lexicon are in git. The loader checks
every CV against the manifest's text hash and stops if one is missing or differs.

### 5. Free the GPU

The Qwen4 server for annotator B uses most of the 16 GB. Stop it, and keep other GPU programs closed for the
whole run:

```bash
tmux attach -t llm      # then Ctrl-C to stop llama-server, and Ctrl-B D to leave tmux
nvidia-smi              # no llama-server process; memory in use should be well under 1 GB
```

Restart it afterwards with the command in the annotator notes, if it is still needed.

### 6. Smoke test (about 10 minutes)

A short run on 60 CVs checks PhoBERT, word segmentation, XLM-R, the learning curve and the explanations
before the long run. It writes to `/tmp/tier2-smoke`, apart from the real runs:

```bash
cd ~/ai-competency-assessment && source .venv/bin/activate
python - <<'PY'
import yaml
c = yaml.safe_load(open("src/cv_analyzer/research/configs/tier2-cvds-v2.yaml", encoding="utf-8"))
c["evaluation"].update(folds=2, seeds=[11], bootstrap=50)
t = c["tier2"]
t["training"]["epochs"] = 2
t["variants"] = {k: t["variants"][k] for k in ("phobert-coral", "xlmr-coral", "phobert-coral-50")}
t["table_3_5"] = ["phobert-coral", "xlmr-coral"]
t["learning_curve"] = ["phobert-coral-50", "phobert-coral"]
c["explain"].update(steps=8, max_steps=16, top_words=5)
c["output"] = "/tmp/tier2-smoke/runs"
c["mlflow"] = {"database": "/tmp/tier2-smoke/mlflow.db", "artifacts": "/tmp/tier2-smoke/mlruns",
               "experiment": "tier2-smoke"}
yaml.safe_dump(c, open("/tmp/tier2-smoke.yaml", "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
PY
mkdir -p /tmp/tier2-smoke
PYTHONPATH=src python -m cv_analyzer.research.tier2 /tmp/tier2-smoke.yaml --limit 60
```

It passes when it ends with a Table 3.5 and `Run: /tmp/tier2-smoke/runs/<run>`. Scores after 2 epochs on 60
CVs mean nothing. Check the per-fold lines: `GPU memory` should stay below about 14 GB. Use `--limit 60` or
more: with fewer CVs the early-stopping split fails with `n_splits=7 cannot be greater than the number of
members in each class`.

### 7. Full run

Run it inside `tmux`, so it survives a closed SSH session, and keep the machine from sleeping:

```bash
tmux new -s tier2
cd ~/ai-competency-assessment && source .venv/bin/activate
export PYTHONPATH=src PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
systemd-inhibit --what=sleep:idle --why="Tier 2 training" \
  python -m cv_analyzer.research.tier2 src/cv_analyzer/research/configs/tier2-cvds-v2.yaml \
  2>&1 | tee -a ~/tier2-$(date +%Y%m%d-%H%M).log
```

If `systemd-inhibit` asks for a password or is refused over SSH, drop the `systemd-inhibit ... \` part and
switch off automatic suspend in Settings → Power instead. Leave tmux with `Ctrl-B D`; return with
`tmux attach -t tier2`. The run directory is `data/cv-private/runs/<run>`, where `<run>` is a UTC time stamp
and a short id, for example `20261217T090104Z-44cb2f20`; find it with `ls -t data/cv-private/runs | head -1`.

It trains 7 configurations × 25 folds plus 15 learning-curve folds: **190 fine-tunes**. Each prints one line,
for example:

```
phobert-coral seed 11 fold 0: 9 epochs (best 5), 412 s, GPU memory 9.8 GB
```

The first five folds of `phobert-coral` (seed 11) also compute the Integrated Gradients explanations, so they
take longer than the rest. The PC smoke test (2026-12-17) suggests 1–4 minutes per fold, so roughly 6–10 hours; the first folds give the real figure. To check
progress and estimate the time left, from a second shell:

```bash
cd ~/ai-competency-assessment && RUN=data/cv-private/runs/$(ls -t data/cv-private/runs | head -1)
python - "$RUN" <<'PY'
import json, sys
from pathlib import Path
done = [json.loads(p.read_text())["seconds"] for p in Path(sys.argv[1], "folds").rglob("*.json")]
mean = sum(done) / max(len(done), 1)
print(f"{len(done)}/190 folds, {mean / 60:.1f} min per fold, about {(190 - len(done)) * mean / 3600:.1f} h left")
PY
watch -n 10 nvidia-smi     # GPU use and memory
```

### 8. If it stops

Each finished fold is saved under `folds/` in the run directory. After a crash, a reboot or `Ctrl-C`, continue
the same run; finished folds are skipped:

```bash
PYTHONPATH=src PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
  python -m cv_analyzer.research.tier2 src/cv_analyzer/research/configs/tier2-cvds-v2.yaml \
  --resume data/cv-private/runs/<run> 2>&1 | tee -a ~/tier2-resume.log
```

- `... differs from data/cv-private/runs/<run>/config.yaml`: the configuration in the clone changed since the
  run started. Restore it (`git status`, `git diff`); do not edit the copy in the run directory.
- `CUDA out of memory`: check with `nvidia-smi` that nothing else holds GPU memory, then resume. If it
  happens again on the same fold, stop and send the log: lowering `max_tokens` changes the configuration and
  needs a new run.
- `... holds other documents than fold ...`: the CV files differ from the ones the run started with. Copy
  `train.jsonl` and `val.jsonl` again from the Mac.

### 9. Copy the results back

When the run ends it prints `Run: data/cv-private/runs/<run>` after Table 3.5, and the run directory holds
`table-3-5.md`, `details.md`, `model-card.md`, `results.json`, `predictions.jsonl`, `explanations.json`,
`environment.json`, `config.yaml` and `folds/`. **Mac:**

```bash
rsync -av <user>@100.122.134.62:~/ai-competency-assessment/data/cv-private/runs/<run> data/cv-private/runs/
scp <user>@100.122.134.62:'~/tier2-*.log' data/cv-private/runs/<run>/
```

The run's MLflow entry stays in `data/cv-private/mlflow.db` on the PC; the run directory holds the same
files. Afterwards, restart the Qwen4 server if needed, and delete `/tmp/tier2-smoke` and the CV files on the PC
(`rm -r ~/ai-competency-assessment/data/cv-private/cvds-v2`) once the results are checked.

## Open

None.

## Known issue

- **The repair message shows the annotators' schema.** Tier 3 reuses `prompts.repair_message`, whose example
  has `evidence` instead of `rationale_span`. It affected 2 of the 2,028 replies of the Tier 3 run, both valid
  after the repair. Appendix E.3.4 states it; a later prompt version should give a Tier 3 example.

`test_cv_pipeline.py::test_synthetic_corpus_meets_the_recall_target` fails on this Mac before and after these
changes: section sequence accuracy is 0.857 against the 0.9 target. CI passed for Phase 5, so this is likely
a difference in the local environment. Not investigated yet.
