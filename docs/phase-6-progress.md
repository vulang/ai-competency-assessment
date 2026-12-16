# Phase 6 — Tier 2 (Transformer) and Tier 3 (LLM)

Status: **started on 2026-12-14.** Tier 3 is done: the full run on the 338 development CVs finished on
2026-12-16 and gives Table 3.6. Tier 2 is next.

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
- **Encoders.** The main encoder is `vinai/phobert-base-v2`, which has the PhoBERT-base architecture and more
  pre-training data than `vinai/phobert-base`. `xlm-roberta-base` is the comparison, because 97 of the 338 CVs
  are in English. PhoBERT needs word-segmented input. The pipeline already uses underthesea
  (`word_tokenize`), so Tier 2 uses it too instead of VnCoreNLP's RDRSegmenter, which needs Java. This is an
  approximation of PhoBERT's pre-training segmentation, and the thesis will say so.
- **Long text.** Each section is encoded in windows of at most 256 tokens for PhoBERT and 512 for XLM-R; the
  window vectors of a CV are pooled. The median CV has 1,554 characters and the longest 4,663, so a CV has
  a few windows. The ablation is section windows against the head of the text.
- **Ordinal head.** Seven CORAL heads (one weight vector and three ordered biases per group) are rank-consistent
  by construction. A 4-class softmax head is the nominal ablation. No `coral-pytorch` dependency: the head
  is a few lines.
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

- [ ] `research/tier2.py`: word segmentation, section windows, shared encoder, seven CORAL heads (softmax
  ablation), class weights, early stopping, same folds as Phase 5 with a fold hash; writes predictions in
  the format of `baselines.py`.
- [ ] Configurations: PhoBERT-base-v2 main, XLM-R-base, ablations (softmax, head-of-text, no class weights,
  frozen encoder); learning curve at 25/50/75/100% of each training fold (one seed).
- [ ] Integrated Gradients (Captum) for a few CVs per group; attention is not used as an explanation.
- [ ] MLflow: checkpoint, seed, learning rate, batch size, epochs, early-stopping rule; model card (Appendix G).
- [ ] Smoke test on this Mac with a tiny random model; full runs on the PC.

Both:

- [ ] `research/compare.py`: read the run directories of Phase 5, Tier 2 and Tier 3; check that they use the
  same manifest, documents and folds; compute Table 3.5 and paired bootstrap differences between tiers.
- [ ] Thesis §3.5, §3.6, Appendix E, F (environment table), G.

## Setting up the PC for Tier 2

This can start before the code is ready:

1. Install Python 3.12 and create a virtual environment in a clone of the repository.
2. Install PyTorch built for CUDA 12.8 or later. The RTX 5070 Ti (Blackwell, sm_120) needs it, and older
   wheels do not run on it: `pip install torch --index-url https://download.pytorch.org/whl/cu128`.
3. `pip install -r requirements-dev.txt`. `transformers` and `captum` will be added there with Tier 2.
4. Copy `data/cv-private/cvds-v2/` (train and validation JSONL) from the Mac. It holds the CV text of
   de-identified public resumes: keep it outside any synced or shared folder.
5. Download the encoders once: `vinai/phobert-base-v2` and `xlm-roberta-base`.

## Open

1. **Acceptance of the proposed decisions above**, in particular fixed Tier 2 hyperparameters and no
   augmentation in the first pass.

## Known issue

`test_cv_pipeline.py::test_synthetic_corpus_meets_the_recall_target` fails on this Mac before and after these
changes: section sequence accuracy is 0.857 against the 0.9 target. CI passed for Phase 5, so this is likely
a difference in the local environment. Not investigated yet.
