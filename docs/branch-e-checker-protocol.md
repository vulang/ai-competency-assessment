# Branch E with a trained checker: protocol

Written on 2026-12-27, before any training run. The earlier results of Branch E stay as reported.

**Questions**

1. Does Branch E get better than Tier 0 and than itself if a trained model checks each passage in its context?
2. Does it then reach Tier 3, the commercial LLM?
3. Does the checker need a large language model, or is XLM-R enough?
4. Does the large language model need fine-tuning?

## Why a checker

Branch E works in two steps: it finds passages, then a matcher decides which behavior indicator each passage supports. The stored results of Phase 7 on
the 338 development CVs show that the second step loses the points.

| Development CVs, 5 groups | Macro-F1 | QWK |
|---|---|---|
| Tier 0 | 0.55 | 0.51 |
| Branch E | 0.55 | 0.45 |
| Tier 3 | 0.69 | 0.83 |
| Branch E's passages, each judged as in the gold labels | 1.00 | 1.00 |

- **The passages are good enough.** They reach 419 to 426 of the 428 cells (CV × group) with gold evidence, depending on the seed.
- **The matcher accepts too much.** Branch E reports evidence in 160 of the 1,938 cells without any; Tier 3 does so in 46. About 77% of these errors are in
  DATA and APPLICATION.
- **The matcher rarely sees high levels.** It gives level 2 or 3 to 27% of the cells that have one; Tier 3 does so for 90%.

The matcher compares a passage with the indicators through embeddings. It does not read the text around the passage.

The last row of the table is a limit, not a forecast. It may also be too high for new CVs, because the rules that find some of the passages were written from the
gold evidence of the training split. The rules were not written from the validation split, though, and the passages reach all of its 50 cells (seed 11).

## Method

1. **Find passages:** as today, with the stored out-of-fold passages of run `20261222T095358Z-47de9a51` and the rules of Tier 0. Nothing is
   trained again.
2. **Check each passage:** the checker reads the section heading, the marked passage and up to 300 characters on each side, within the section. For each of the seven groups it gives the
   probability of at least level 1, 2 and 3.
3. **Level of a group:** for each level, take the highest probability over all passages of the CV. The group gets the highest level
   whose probability is at least 0.5, or level 0.
4. **Evidence:** the passages that reach this level. In the system, the current matcher would name the indicator, limited to those of the same
   group and level. This experiment does not evaluate that step.

In the gold labels, the level of a group is always the highest level among its evidence passages, in all 428 cells. Step 3 follows this rule.

## Versions

| Version | Checker | Training data | Role |
|---|---|---|---|
| `e-current` | — | — | reference |
| `check-xlmr` | XLM-R base | silver, then gold | **candidate** |
| `check-llm` | open-weight LLM of 8 billion parameters, fine-tuned with LoRA | silver, then gold | **candidate** |
| `check-xlmr-gold` | XLM-R base | gold only | effect of the silver data |
| `llm-untrained` | the same LLM without fine-tuning | — | effect of the fine-tuning |
| `tier1-silver` | — (`logreg-cumulative` on the whole CV) | gold and silver together | extra baseline: is more data enough? |

Only the two candidates can replace Branch E, whatever the results of the others.

**Without fine-tuning,** the LLM gets a question for each passage and group. It names the group and its indicators per level and asks for one digit
from 0 to 3. The scores of the four digits give the probabilities for steps 3 and 4. The question is fixed in the code and is not tuned.

**Choice of the LLM.** It must not come from a family that annotated cvds-v2 (Gemini and Gemma, Qwen), from OpenAI or from DeepSeek, the maker of the
Tier 3 model. It needs a licence that allows use in the system. Two models qualify: `ibm-granite/granite-4.1-8b` and `mistralai/Ministral-3-8B-Instruct-2512`,
both Apache 2.0. Neither model page lists Vietnamese. The choice is made before training and without gold labels: the model that
predicts the text of 200 Vietnamese silver CVs better, in bits per character (first 1,500 characters of each), is used. A model that cannot be trained in 4 bits on the RTX 5070 Ti (16 GB) is left out.

**Result (2026-12-28): Ministral 3 8B.** It needs 0.94 bits per character on the 200 CVs, Granite 4.1 8B needs 4.47. Because Granite's value is so high, both
models were checked again on 10 Vietnamese and 10 English CVs:

| Bits per character | Vietnamese | English |
|---|---|---|
| Ministral 3 8B | 1.03 | 0.85 |
| Granite 4.1 8B | 4.46 | 1.29 |

Granite loads correctly: it completes English text and gives the same values with its original tokenizer file. It is weak in Vietnamese. The value 0.94 was measured before
a known error in the word pattern of Ministral's tokenizer was corrected; the check and all later steps use the corrected tokenizer. The gap is far larger than
this could explain.

## Training data

A passage gets, for each group, the highest level of the evidence it overlaps. Overlap means at least half of the shorter of the two.

- **Gold:** about 2,200 to 2,500 passages per seed, a third of them with evidence. In the passages of one seed (11), 760 passage × group pairs have level 1, 203 have level 2 and 11 have
  level 3. In each fold, the checker trains only on the CVs of the training part.
- **Silver:** the 2,994 CVs of [the silver-evidence experiment](branch-e-silver-protocol.md), 2,074 of them in Vietnamese. They hold 4,450 quotes: 3,469 at level 1,
  944 at level 2 and 37 at level 3. Together with the passages of the Tier 0 rules this gives 11,950 passages, of which 4,121 show evidence.
- **Incomplete quotes:** the silver quotes cover only about half of the evidence. A passage without a quote therefore counts as level 0 only in
  groups where the whole CV has level 0. In the other groups it is ignored.
- **No new labels:** nothing is sent to an LLM service, and the experiment has no API cost.

## Settings

Nothing is searched. All values are fixed here.

| | XLM-R | LLM |
|---|---|---|
| Trained part | whole model and output heads | LoRA (rank 16, alpha 32, dropout 0.05) and output heads; base model in 4 bits |
| Learning rate, model / heads | 2e-5 / 1e-3 | 1e-4 / 1e-3 |
| Passages per batch | 16 | 16 |
| Dropout before the heads, weight decay, warm-up | 0.1, 0.01, 0.1 | 0.1, 0.01, 0.1 |
| Silver step, at most | 6 epochs, patience 2 | 2 epochs, patience 1 |
| Gold step, at most | 20 epochs, patience 4 | 6 epochs, patience 2 |
| Longest input | 512 tokens | 512 tokens |

- **Output:** ordinal heads, as in Tier 2, for both trained models. The LLM writes no text, so it cannot invent evidence.
- **No class weights.** They are a likely cause of the high levels of Tier 2.
- **Early stopping:** on a part of the training fold, as in the earlier experiments. The silver step runs once per seed.
- **Folds and seeds:** the five folds and five seeds of Phase 7. If the timing test puts `check-llm` above 24 hours in total, it uses the
  first three seeds, and so does `llm-untrained`. This is decided before any result is seen.
  **Result (2026-12-28): five seeds.** One training passage takes 0.161 seconds and one prediction 0.049 seconds, with 7.9 GB of GPU memory. That is at
  most 3.2 hours for the first seed and about 16.5 hours for all five, because the other seeds have up to 2,523 passages instead of 2,235.
- **`tier1-silver`:** the settings and search of `logreg-cumulative` in Phase 5; every silver CV counts as one gold CV.
- Training runs on the RTX 5070 Ti PC.

## Decision

The reference `e-current` is run `20261226T060338Z-sensitivity-branch_e-af990f7b`, original text. All comparisons use the 338 development CVs and paired 95% bootstrap intervals over CVs. Macro-F1 is over the five groups with enough data.

**A. A better Branch E.** A candidate passes if all of these hold:

1. macro-F1 and QWK are above `e-current`, and both intervals exclude 0;
2. macro-F1 and QWK are above Tier 0, and both intervals exclude 0;
3. it misses at most 0.29 of the evidence in other software jobs and 0.25 in business and design jobs, the rates of Tier 0;
4. its false-evidence rate is not above that of `e-current` (0.085 in the reference run).

**B. Compared with Tier 3.** This is reported for each candidate that passes A. It does not decide which version is used.

| Difference from Tier 3, macro-F1 and QWK | Conclusion |
|---|---|
| Both intervals above 0 | better than Tier 3 |
| Both intervals above −0.05 | not meaningfully worse than Tier 3 |
| Otherwise | the gap is reported |

**C. Which version is used**

| Result | Branch E becomes |
|---|---|
| No candidate passes A | `e-current`; reported as a negative result |
| One passes | that candidate |
| Both pass | `check-xlmr`, unless `check-llm` is better in both macro-F1 and QWK, with intervals that exclude 0 |

`check-xlmr` is preferred because it is much smaller and does not need a GPU server.

No setting, threshold or criterion is changed after the results are seen. A failed candidate is not repaired and tried again on these CVs.

## Result (2026-12-29): no candidate passes

Branch E stays `e-current`. This is a negative result, and the final check on the reserved CVs does not take place.

| Version | Macro-F1 (5 groups) | QWK | False evidence | Missed: other software | Missed: business and design | Level 2–3 recognised |
|---|---|---|---|---|---|---|
| Tier 0 | 0.547 | 0.510 | 0.095 | 0.29 | 0.25 | 0.44 |
| `e-current` | 0.558 | 0.452 | 0.085 | 0.23 | 0.19 | 0.29 |
| `check-xlmr` | 0.499 | 0.419 | 0.021 | 0.56 | 0.48 | 0.09 |
| `check-llm` | 0.542 | 0.521 | 0.014 | 0.54 | 0.47 | 0.37 |
| `check-xlmr-gold` | 0.447 | 0.278 | 0.019 | 0.75 | 0.74 | 0.17 |
| `llm-untrained` | 0.128 | 0.131 | 0.800 | 0.00 | 0.00 | 1.00 |
| `tier1-silver` | 0.586 | 0.451 | 0.045 | 0.62 | 0.52 | 0.70 |
| Tier 3 | 0.686 | 0.831 | 0.024 | 0.13 | 0.06 | 0.90 |

| Criterion | `check-xlmr` | `check-llm` |
|---|---|---|
| 1. Above `e-current` | no: macro-F1 −0.087 to −0.033, QWK −0.078 to +0.002 | no: macro-F1 −0.067 to +0.017, QWK +0.014 to +0.118 |
| 2. Above Tier 0 | no: macro-F1 −0.082 to +0.018, QWK −0.208 to −0.024 | no: macro-F1 −0.047 to +0.057, QWK −0.109 to +0.082 |
| 3. Missed evidence | no | no |
| 4. False evidence | yes | yes |

**Answers to the questions**

1. No. The checker removes most false evidence, but it also rejects about half of the real evidence in the two job families. `check-llm` is above `e-current` in QWK only.
2. No. Both stay clearly below Tier 3: `check-llm` by 0.080 to 0.204 in macro-F1 and by 0.244 to 0.372 in QWK.
3. `check-llm` is better than `check-xlmr` in macro-F1 (+0.002 to +0.070) and QWK (+0.055 to +0.148). Neither is good enough.
4. Yes. Without training the LLM reports evidence in 80% of the cells that have none.

The silver CVs help: `check-xlmr` is above `check-xlmr-gold` by 0.035 to 0.072 in macro-F1 and by 0.114 to 0.166 in QWK.

**More data for a simple model:** `tier1-silver` is above `logreg-cumulative` of Phase 5 (macro-F1 0.501, QWK 0.381) in both scores.

| `tier1-silver` minus | Macro-F1 | QWK |
|---|---|---|
| Tier 1 without silver CVs | +0.033 to +0.118 | +0.042 to +0.099 |
| Tier 0 | −0.017 to +0.100 | −0.173 to +0.014 |
| `e-current` | −0.029 to +0.067 | −0.042 to +0.037 |
| Tier 3 | −0.176 to −0.037 | −0.431 to −0.311 |

It has the highest macro-F1 after Tier 3, but it is not shown to be better than Tier 0 or `e-current`. It still misses 62% and 52% of the evidence in the two job
families (80% and 71% without silver CVs), so it would fail criterion 3 as well. It gives no evidence passages. More data alone is therefore not enough.

**Runs:** `20261228T132244Z-check-xlmr-535469f8`, `20261228T140821Z-check-xlmr-gold-535469f8`, `20261228T144106Z-check-llm-535469f8`,
`20261229T023652Z-llm-untrained-535469f8` and `20261229T042927Z-tier1-silver-535469f8`. A first run of `tier1-silver` stopped before training because of an error in the
code. The complete run uses the corrected code and the same settings.

### Exploration after the result

This part was not planned and does not change the decision.

- **The checkers rank passages well but give low probabilities.** For the four largest groups, the area under the ROC curve is 0.86 to 0.96 for `check-xlmr` and 0.91 to 0.96
  for `check-llm`. Only about half of the evidence passages reach 0.5.
- **A lower threshold would not be enough.** With a threshold chosen for each fold on the other folds, `check-llm` reaches macro-F1 0.549 and QWK 0.589, `check-xlmr` 0.568 and
  0.495. Both then meet criteria 3 and 4, and both still fail 1 and 2. Tier 3 stays far ahead.
- **A possible cause is the gold passages.** About 90% of the passages that a checker accepts against the gold labels are in groups where the CV does have evidence. The gold labels may not mark every
  passage that shows it, and training then treats the unmarked ones as level 0. This was not tested.

## Final check on new CVs

The development CVs have been used for many comparisons. If a candidate passes A, one evaluation follows on the 100 reserved profiles
(`data/cv-private/djinni-test-2`), which nobody has opened. The locked test set of cvds-v2 is not used again.

- A person labels them with guide v4 and sees no model output.
- The chosen version, `e-current`, Tier 0 and Tier 3 are run once. Tier 3 would cost about $0.25 for three repeats.
- **100 CVs show only large differences.** Resampled from the development CVs, the interval of the difference between Branch E and Tier 3 is about ±0.12
  for macro-F1 and ±0.16 for QWK. Such a check can confirm a clear improvement. It cannot show that two methods are equally good.
- The profiles are in English, while 71% of the development CVs are in Vietnamese. Whether some are translated, and whether more CVs are
  labelled, is decided before the file is opened.

## Steps

| Step | Where | Done when |
|---|---|---|
| 1. Code, settings file and tests | Mac | the tests pass with tiny models |
| 2. Choice of the LLM and timing test on one fold, without scores | PC | the model and the number of seeds are recorded here |
| 3. `tier1-silver`, `check-xlmr-gold`, `check-xlmr` | PC | the three runs are complete |
| 4. `check-llm`, `llm-untrained` | PC | both runs are complete |
| 5. Decision and report | Mac | the result is recorded here, whatever it is |

Step 4 runs whatever step 3 shows, because question 3 needs both.

All settings are in `configs/branch-e-checker-cvds-v2.yaml`. On the PC, with `requirements-tier2.txt` and `requirements-checker.txt` installed:

```bash
export PYTHONPATH=src CONFIG=src/cv_analyzer/research/configs/branch-e-checker-cvds-v2.yaml
python -m cv_analyzer.research.branch_e_checker choose $CONFIG
python -m cv_analyzer.research.branch_e_checker timing $CONFIG
python -m cv_analyzer.research.branch_e_checker train $CONFIG --version check-xlmr
```

`chosen_llm` in the settings file is set from the result of `choose` before `timing`. `--resume RUN` continues an interrupted checker run.

## Limits to state in the thesis

- The silver labels, their quotes and most translations come from a commercial LLM, Claude Haiku 5.5. The trained checker runs without one.
- The gold labels started from two LLMs that followed the same guide as the prompt of Tier 3. This favours Tier 3, and by an unknown amount.
- Level 3 has too few examples to learn reliably, and CRITICAL_THINKING, ETHICS and TOOLS have few or none.
- The LLM checker is built on a model that others pre-trained, as XLM-R and BGE-M3 are. What it learned from in pre-training is not fully known.
- Branch E misses much of the evidence in text without diacritics or line breaks because the passages are not found. The checker does not change this.
