# Branch E with silver evidence and Vietnamese translation: protocol

Written on 2026-12-26, before any translation or training run; only the cost limit was set after the translation trial had run. The Phase 7 and Phase 10 results of Branch E stay as reported.

**Questions**

1. Does training on copies without diacritics stop Branch E from missing evidence in Vietnamese text without diacritics?
2. Do 3,000 more CVs with evidence quoted by an LLM, 70% of them translated into Vietnamese, make Branch E better?

**Known before this plan.** On the 338 development CVs, in run `20261226T060338Z-sensitivity-branch_e-af990f7b`:

| Current Branch E | Original text | Without diacritics |
|---|---|---|
| Macro-F1 (5 groups) | 0.558 | 0.482 |
| QWK | 0.452 | 0.319 |
| Gold evidence missed, the 243 CVs that the rewriting changes | 0.13 | 0.67 |
| False evidence, all CVs | 0.08 | 0.04 |

On a check of 30 CVs without diacritics, the span model found about a third of its usual spans. By language, Branch E misses 0.15 of the evidence in Vietnamese CVs and
0.18 in English CVs, so language alone is not its weak point.

## Data

- **Silver CVs:** the 3,000 profiles of [the Tier 2 experiment](tier2-silver-protocol.md), with the same labels. They share no profile,
  near-duplicate or long sentence with cvds-v2 or the 100 reserved profiles.
- **Silver evidence:** the stored replies of Claude Haiku 5.5 already quote the evidence: 4,462 quotes in 1,709 CVs. The other 1,291 CVs
  are examples without evidence. For comparison, cvds-v2 has 681 gold passages in 194 development CVs.
- **Quality of these quotes** on 120 development CVs: 83% of the quoted text lies inside gold evidence, but the quotes cover only 51% of the gold
  evidence text. The prompt does not ask for every passage.
- **Translation:** 70% of the 3,000 CVs, chosen by a seeded hash of their ID, are translated into Vietnamese. 71% of the development CVs are
  Vietnamese. The other 30% stay in English.
- **Copies without diacritics:** every Vietnamese training CV also appears once without diacritics. Removing them does not change the
  length of the text, so the evidence positions stay valid.

## Translation

Claude Haiku 5.5 translates with the rules of `translate-v1`, the prompt used for cvds-v2, and also returns the Vietnamese wording of each quote.
Only de-identified text is sent. A CV gets one repair attempt. It is left out if a translation check of `public_resumes.py` fails or a
quote cannot be found in the translated text.

1. **Trial:** 20 CVs with evidence. The owner reads them against the originals. The trial passes if at least 18 have the same meaning and
   their evidence in the right place.
2. **All selected CVs,** if the trial passes. If fewer than 80% of them pass the automatic checks, the experiment stops.

The trial cost $0.02, which projects to about $1.95 for all 2,080 selected CVs. Translation stops at $2.50.

**Result (2026-12-26): passed.** The owner accepted all 20 trial translations. Of the 2,080 selected CVs, 2,074 (99.7%) passed the automatic
checks, 39 of them after a repair, for $1.95. The training data has 2,994 CVs, 2,074 in Vietnamese and 920 in English. 1,704 of them have
evidence, with 4,450 quotes. With the copies without diacritics this makes 5,068 texts.

## Training

| Version | Before the gold step | Gold step | Role |
|---|---|---|---|
| `e-current` | — | gold CVs | reference; the run named above, not repeated |
| `e-nodia` | — | gold CVs and their copies without diacritics | small change, without an LLM |
| `e-silver` | silver CVs and their copies without diacritics | as `e-nodia` | **main candidate** |

- **Span model:** XLM-R with the settings of Phase 7. `e-silver` is first trained on the silver CVs, once per seed, for at most 6 epochs with
  patience 2, as in the Tier 2 experiment. Nothing is searched.
- **Matcher:** fitted in each fold on the gold spans and, for the two new versions, their copies without diacritics. It never sees silver
  evidence: the quotes miss about half of the evidence, which it would learn as counterexamples.
- **Thresholds:** tuned in each fold on the original text of the training CVs, as in Phase 7.
- **Folds:** the five folds and five seeds of Phase 7. A CV and its copy are always on the same side of a split, also for early stopping.
- **Commands and settings:** `configs/branch-e-silver-cvds-v2.yaml`.
- Training runs on the RTX 5070 Ti PC and should take about three hours. This is estimated from the Phase 10 run.

## Decision

A new version **passes** if all of these hold on the 338 development CVs. Intervals are paired 95% bootstrap intervals of the difference from
`e-current`.

1. Without diacritics, it misses at most 0.33 of the gold evidence in the 243 changed CVs, half of today's 0.67.
2. Without diacritics, macro-F1 (5 groups) and QWK are higher, and both intervals exclude 0.
3. On the original text, neither macro-F1 nor QWK gets clearly worse: both intervals stay above −0.02.
4. On the original text, it misses at most 0.29 of the evidence in other software jobs and 0.25 in business and design jobs, the rates of Tier 0.
5. False evidence is at most 0.10, the rate of Tier 0, both on the original text and without diacritics.

| Result | Branch E becomes |
|---|---|
| Neither version passes | `e-current`; reported as a negative result |
| Only one version passes | that version |
| Both pass | `e-nodia`, unless `e-silver` beats it on the original text in both macro-F1 and QWK, with intervals that exclude 0 |

`e-nodia` is preferred because it needs no labels from a commercial LLM. No setting is changed after the results are seen.

The other six rewritings of Phase 10 are also run and reported, but do not decide. Lost line breaks are not addressed here: that loss
comes from section detection, not from the training data.

The development CVs have been used for many comparisons, so a version that passes still needs a check on new data. The 100 reserved
profiles (`data/cv-private/djinni-test-2`) remain unopened for this. They need labels from a person who sees no model output, so the owner
decides on that evaluation after the result. The locked test set of cvds-v2 is not used again.

## Result (2026-12-26): neither version passes

Runs `20261226T150903Z-e-nodia-5d438468` and `20261226T155643Z-e-silver-5d438468` (commit `e2adfc1`, clean tree, RTX 5070 Ti). The decision is in
`decision.json` of the second run.

| Criterion | `e-nodia` | `e-silver` | Needed |
|---|---|---|---|
| 1. Evidence missed without diacritics | 0.20 | 0.18 | at most 0.33 |
| 2. Without diacritics, difference in macro-F1 and QWK | +0.014 to +0.046, +0.041 to +0.101 | +0.021 to +0.055, +0.062 to +0.122 | both above 0 |
| 3. Original text, difference in macro-F1 and QWK | −0.011 to +0.013, −0.017 to +0.016 | **−0.021 to +0.010, −0.031 to +0.013** | both above −0.02 |
| 4. Evidence missed, other software / business and design | 0.22 / 0.15 | 0.21 / 0.14 | at most 0.29 / 0.25 |
| 5. False evidence, original / without diacritics | **0.102 / 0.103** | 0.088 / 0.087 | at most 0.10 |

Bold: not met.

| Model | Macro-F1 (5 groups), QWK, original | Macro-F1 (5 groups), QWK, without diacritics | Evidence missed, original (all CVs) | Evidence missed, without diacritics (243 CVs) |
|---|---|---|---|---|
| `e-current` | 0.558, 0.452 | 0.482, 0.319 | 0.15 | 0.67 |
| `e-nodia` | 0.558, 0.451 | 0.511, 0.389 | 0.11 | 0.20 |
| `e-silver` | 0.554, 0.446 | 0.519, 0.410 | 0.12 | 0.18 |

- **Copies without diacritics work.** Both versions miss 18–20% of the evidence in such text instead of 67%.
- **They cost some precision.** On the original text, false evidence rises from 0.085 to 0.102 with `e-nodia` (+0.013 to +0.022), just above the limit.
- **The silver CVs do not improve the scores on the original text.** Compared with `e-nodia`, neither macro-F1 (−0.019 to +0.008) nor QWK
  (−0.029 to +0.015) changes measurably. The scores of `e-silver` are not measurably lower than those of `e-current` either, but its
  intervals are too wide to rule out a loss of 0.02.
- **Lost line breaks remain a weakness.** 74% of the evidence is lost with `e-nodia` and 85% with `e-silver`, against 86% with `e-current`.
- The other five rewritings cost each version at most 8% of its evidence.

By the rule above, Branch E stays `e-current`, and the reserved profiles stay unopened.

## Limits to state in the thesis

- The evidence in the silver CVs was quoted, and most of it translated, by a commercial LLM. No person checks it beyond the trial. The trained model runs
  without an LLM.
- The same model, Claude Haiku 5.5, labelled and translated the silver CVs, so its habits can affect both. The Vietnamese CVs of cvds-v2 were
  translated by another model, `openai/gpt-4.1`, and may differ in style.
- The quotes are incomplete, so the first training step teaches the span model to skip some real evidence. The gold step may not
  fully correct this.
- `e-silver` changes the amount of data and its language together, so its result does not show what the translation alone contributes.
- Text without diacritics is produced by a program. People who type without diacritics may also shorten words or make other changes.
