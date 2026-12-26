# Tier 2 with silver labels: protocol

Written on 2026-12-25, before any silver label or training run. The Phase 6 notes rule out further tuning of Tier 2 on its own results,
so this is a separate experiment with new training data. The Phase 6 results stay as reported.

**Question.** Does pre-training on many automatically labelled CVs make the Transformer good enough to be the main method?
In Phase 6 `xlmr-coral` reached macro-F1 0.44 (5 groups) and QWK 0.32, below the rules of Tier 0 (0.55 and 0.51). It missed about
70% of the evidence outside data and AI jobs, and its learning curve suggests that 338 CVs are few for this task.

## Data

- **New profiles:** 3,000 English profiles from the Djinni dataset (MIT), half from data and AI jobs and half from other software,
  business and design jobs. About 70% mention AI. They are de-identified before anything is sent.
- **No overlap:** the 400 source profiles of cvds-v2, the 100 reserved profiles below, near-duplicates of either and profiles that share a
  long sentence with either are left out. This check reads the English originals of the locked test CVs, never their labels.
- **Labeller:** Claude Haiku 5.5 with the zero-shot prompt of Tier 3 (`tier3-v1`). It did not annotate or translate cvds-v2 and is not
  the Tier 3 model. No person checks these silver labels.

## Check of the labeller

Before the 3,000 profiles, the labeller labels 120 development CVs, 40 per job family. It passes if both hold:

- QWK against the gold labels is at least 0.70;
- outside data and AI jobs it misses no more evidence than Tier 0 on the same CVs.

If it fails, labelling stops, and the prompt is not tuned on these CVs.

**Result (2026-12-25): passed.**

| 120 development CVs | Claude Haiku 5.5 | Tier 0 |
|---|---|---|
| QWK | 0.73 | 0.59 |
| Macro-F1 (5 groups) | 0.80 | 0.61 |
| Evidence missed outside data and AI jobs | 5% | 39% |

The 3,000 profiles were then labelled. Every reply was valid, and check and labels cost $8.76 together. By job family, 79% of the data and AI profiles,
32% of the other software profiles and 38% of the business and design profiles have a level above 0 in some group.

## Training

XLM-R base with CORAL heads, first on the silver labels, then on the gold labels of each training fold. The gold step, the five folds and the five seeds are
those of `xlmr-coral` in Phase 6. All settings are in `configs/tier2-silver-cvds-v2.yaml` and are not searched.

| Variant | Silver CVs | Gold step | Role |
|---|---|---|---|
| `silver-3000-gold` | 3,000 | yes | **main configuration** |
| `silver-1000-gold` | 1,000 | yes | effect of the amount of silver data |
| `silver-3000` | 3,000 | no | effect of the gold labels |
| `xlmr-coral` (Phase 6 run) | 0 | yes | reference |

## Decision

`silver-3000-gold` becomes a candidate for the main method if all of these hold on the 338 development CVs:

1. macro-F1 (5 groups) is above Tier 0, and the paired 95% interval of the difference excludes 0;
2. the same for QWK;
3. it misses at most 0.29 of the evidence in other software jobs and 0.25 in business and design jobs, the rates of Tier 0.

The other two variants cannot replace it, whatever their results. If it fails, the experiment is reported as a negative result.

If it passes, one evaluation on a new test set follows. For it, 100 profiles are reserved (`data/cv-private/djinni-test-2`), labelled by
a person who sees no model output. The locked test set of cvds-v2 is not used again.

## Result (2026-12-26): failed

Training run `20261226T003759Z-96e16407` (commit `7b089ec`, clean tree, RTX 5070 Ti), comparison `20261226T044134Z-e1fd28f6`, groups
`20261226T043427Z-fairness-daf8b7a8`.

| Criterion for `silver-3000-gold` | Result | Needed | Met |
|---|---|---|---|
| Macro-F1 (5 groups), difference from Tier 0 | 0.43 against 0.55 (−0.18 to −0.08) | above 0 | no |
| QWK, difference from Tier 0 | 0.36 against 0.51 (−0.26 to −0.08) | above 0 | no |
| Evidence missed, other software jobs | 0.58 | at most 0.29 | no |
| Evidence missed, business and design jobs | 0.45 | at most 0.25 | no |

| Model | Macro-F1 (5 groups) | QWK | MAE | False evidence | Missed: data and AI / other software / business and design |
|---|---|---|---|---|---|
| Tier 0 | 0.55 | 0.51 | 0.14 | 0.10 | 0.13 / 0.29 / 0.25 |
| `xlmr-coral` (Phase 6) | 0.44 | 0.32 | 0.26 | 0.16 | 0.10 / 0.68 / 0.71 |
| `silver-1000-gold` | 0.43 | 0.32 | 0.28 | 0.16 | 0.07 / 0.64 / 0.60 |
| **`silver-3000-gold`** | 0.43 | 0.36 | 0.25 | 0.12 | 0.10 / 0.58 / 0.45 |
| `silver-3000` | 0.41 | 0.34 | 0.30 | 0.16 | 0.06 / 0.46 / 0.30 |
| Branch E | 0.55 | 0.45 | 0.13 | 0.08 | 0.14 / 0.26 / 0.18 |

- **Silver labels helped a little.** Against `xlmr-coral`, QWK rises by 0.04 (+0.02 to +0.07) and false evidence falls by 0.04 (−0.06 to −0.03).
  Macro-F1 does not change measurably. With 1,000 silver CVs neither QWK nor macro-F1 changes measurably, and MAE
  gets slightly worse (+0.00 to +0.03).
- **The levels are too high.** 45% of the cells with gold level 1 get level 2 or 3, against 5% for Tier 0. The balanced class weights, which make
  the rare high levels count more, are a likely cause; this was not tested.
- **The job family still matters.** The labeller missed 5% of the evidence outside data and AI jobs in its check, but the model trained on its labels
  misses 45–58%. Fine-tuning on the gold labels makes this worse than silver labels alone.

By the rule above, Tier 2 does not become the main method, and the reserved profiles stay unopened.

## Limits to state in the thesis

- The silver labels come from a commercial LLM, although the trained model runs without one.
- Tier 2 can learn systematic errors of the labeller.
- The new profiles are in English, while 71% of the development CVs are in Vietnamese. Results are reported per language.
