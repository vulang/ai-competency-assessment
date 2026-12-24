# Appendix G (draft) — Model card, dataset datasheet, leakage and duplicate checks

Status: **Draft.** G.1 and G.3 are written; G.2 is the datasheet in [cv-datasheet.md](cv-datasheet.md). All three
are in the thesis, in Vietnamese, as Appendix G of v8.7.

The thesis lists Appendix G as the model card, the datasheet of cvds-v2, and the leakage and duplicate checks.
Every figure in G.1 comes from the Tier 2 run `20261219T033956Z-3b171c94` and the comparison runs
`20261219T081127Z-b892a46b` (tiers) and `20261219T081217Z-1cca5435` (Tier 2 ablations); G.3 comes from the
leakage run `20261219T084602Z-e8945596`. All are in `data/cv-private/runs/`.

## G.1 Model card: Tier 2, XLM-R with section pooling and ordinal heads (`xlmr-coral`)

Format after Mitchell et al., *Model Cards for Model Reporting* (2019). The roadmap asks for a card for the best
Tier 2 model. The rule fixed before the run, the highest macro-F1 over the learnable groups among the seven
configurations of Table 3.5, picks this one. It ties at two decimals with PhoBERT without class weights, and its
difference from the main PhoBERT configuration on that measure is not clear (paired 95% interval −0.01 to +0.02).

### Model details

- **Developed by** the thesis author within AI-CAS, December 2026, for the comparison of model tiers (RQ2).
- **Type:** multi-output ordinal text classifier. A shared encoder reads the whole CV; seven CORAL heads, one
  per competency group, each give a level 0–3 (no evidence, Basic, Intermediate, Advanced).
- **Encoder:** `FacebookAI/xlm-roberta-base` at revision `e73636d4f797dec63c3081bb6ed5c7b0bb3f2089` (MIT
  licence), fully fine-tuned.
- **Input:** de-identified CV text, split into sections by the preprocessing pipeline (`pp-v1`). Each section is
  encoded in windows of at most 512 tokens, without word segmentation. The first-token vectors of all of a CV's
  windows are averaged into one CV vector. On cvds-v2 a CV has 3 windows at the median and 7 at most; the limit
  of 16 windows truncated no CV.
- **Output:** per group, a level and a confidence. A CORAL head has one weight vector and three ordered
  thresholds (Basic or above, Intermediate or above, Advanced), so its levels are rank-consistent. The level is
  the number of thresholds whose probability passes 0.5. The confidence is the probability of that level; it
  is not calibrated (calibration is Phase 7).
- **Rare levels:** a threshold with fewer than 3 training examples on either side is not learned and outputs
  the share of positives, which stays below 0.5. On cvds-v2 the model therefore never predicts Advanced, and
  predicts Intermediate only in Foundation, Data and AI application.
- **Training:** AdamW, learning rate 2e-5 for the encoder and 1e-3 for the heads, weight decay 0.01, 10%
  warm-up then linear decay, dropout 0.1, gradient clipping 1.0, batches of 8 CVs, bf16. Class weights are
  balanced per threshold. Early stopping watches the loss on a stopping part held out from the training fold by
  leak group, stops after 4 epochs without improvement (at most 20), and keeps the best epoch. These values
  were fixed in advance, not searched.
- **Software and hardware:** commit `56b69be`, Python 3.12.16, PyTorch 2.11.0+cu128, transformers 5.27.1, on an
  NVIDIA RTX 5070 Ti (16 GB). A fine-tune took 78 s on average and at most 9.7 GB of GPU memory; it ran 13.6
  epochs on average, with the best epoch 9.7 (between 6 and 19).
- **No fitted model is released.** The card describes the configuration as evaluated: 25 fold models, each
  scored on CVs it did not see and then discarded. A model for use would be trained on all 338 development
  CVs; it was not trained, because the recommendation below is not to use this tier.

### Intended use

- **Intended:** the comparison of model tiers in the thesis (Chapter 3, §3.5), as the strongest configuration
  of Tier 2 on cvds-v2.
- **Out of scope:**
  - hiring, admission or any other decision about a person;
  - reading level 0 as low ability: it means the CV shows no evidence;
  - real Vietnamese student CVs, until it is evaluated on them;
  - use without the evidence spans and the test results that AI-CAS shows beside a level. This model gives no
    evidence spans.
- **Not recommended for AI-CAS.** On the same CVs, Tier 0 (lexicon and rules), Tier 1 (TF-IDF and logistic
  regression) and Tier 3 (an LLM) are all better on QWK, learnable macro-F1, MAE and false-evidence rate (see
  Quantitative analyses).

### Factors

- **Reported:** the seven competency groups; the four levels; the CV's language (240 Vietnamese, 97 English, 1
  undetermined); the public-resume sample (the first, 218 development CVs, and the second, 120 longer CVs that
  all mention AI); and the split (299 train and 39 validation CVs). Tier 0's lexicon was written from the train
  split, so the validation CVs are the fairest comparison with it.
- **Not evaluated:** gender, school, year of graduation and other background attributes. The public resumes
  carry none of them, and the model never sees them. The fairness and proxy analysis is Phase 10.

### Metrics

- **Macro-F1 over the learnable groups** (Foundation, Data, AI application, Tools, Future of work) is the main
  measure. The seven-group macro-F1 is also given, but a group whose labels and predictions are all 0 scores
  1.0, which flatters any model that predicts 0 for Ethics.
- **QWK** per group, averaged over the groups where it is defined; **MAE** in levels; **level-0 F1** and the
  **false-evidence rate** (label 0, prediction Basic or above), over all CV × group cells; F1 per level;
  exact-level accuracy against coverage when cells are sorted by confidence.
- **Uncertainty:** each figure is the mean ± standard deviation over the five repeats of the folds, with a 95%
  bootstrap interval over documents (1,000 resamples). Differences between models are paired: every resample
  applies to every model.

### Evaluation data

- The 338 development CVs of cvds-v2 (train and validation), out of fold: repeated stratified group 5-fold with
  seeds 11, 23, 37, 41 and 53, the folds of Tiers 0 and 1 (fold hash `21509117f180…`). A person's CVs, a
  resume and its translation, and near-duplicates always share a fold.
- Gold labels: two LLM annotators under guide `cv-guide-v4`, with a person adjudicating their disagreements
  (G.2). Per repeat there are 1,938 level-0 cells, 348 Basic, 76 Intermediate and 4 Advanced.
- The locked test set (56 CVs) was not read. It is opened once, for the final comparison after Phase 7.

### Training data

- In each fold, about 270 development CVs: 231–232 to fit and 39 for early stopping.
- The CVs are public profiles of IT candidates from the Djinni Recruitment Dataset (2020–2023), de-identified,
  about 70% machine-translated into Vietnamese; no real student CV (G.2).
- Critical thinking has 5 labels above 0 and Ethics none, so the model cannot learn them; Tools has 10.

### Quantitative analyses

Overall (mean ± SD over repeats, 95% interval):

| Measure | XLM-R (`xlmr-coral`) | Tier 0 | Tier 1 | Tier 3 (zero-shot) |
|---|---|---|---|---|
| Macro-F1, learnable groups | 0.44 ± 0.01 (0.42–0.50) | 0.55 | 0.50 | 0.69 |
| Macro-F1, seven groups | 0.52 ± 0.01 (0.51–0.57) | 0.53 | 0.57 | 0.73 |
| QWK | 0.32 ± 0.02 (0.29–0.35) | 0.51 | 0.38 | 0.83 |
| MAE | 0.26 ± 0.02 (0.24–0.29) | 0.14 | 0.14 | 0.06 |
| Level-0 F1 | 0.89 ± 0.01 (0.87–0.90) | 0.93 | 0.94 | 0.98 |
| False-evidence rate | 0.16 ± 0.02 (0.14–0.18) | 0.10 | 0.06 | 0.02 |

Paired differences, this model minus the other (mean, 95% interval):

| Other model | Macro-F1 learnable | QWK | MAE | False-evidence rate |
|---|---|---|---|---|
| Tier 0 | −0.11 (−0.14 to −0.05) | −0.19 (−0.30 to −0.12) | +0.12 (+0.09 to +0.15) | +0.06 (+0.04 to +0.09) |
| Tier 1 (Logistic Regression, cumulative) | −0.07 (−0.09 to −0.04) | −0.06 (−0.09 to −0.03) | +0.12 (+0.10 to +0.14) | +0.10 (+0.08 to +0.12) |
| Tier 2, PhoBERT main configuration | +0.01 (−0.01 to +0.02) | +0.03 (+0.01 to +0.05) | −0.00 (−0.02 to +0.01) | −0.02 (−0.03 to −0.00) |
| Tier 3 (zero-shot) | −0.25 (−0.31 to −0.19) | −0.51 (−0.56 to −0.44) | +0.20 (+0.18 to +0.23) | +0.14 (+0.12 to +0.16) |

By group (macro-F1 / QWK / MAE):

| Group | XLM-R | Tier 0 (QWK) |
|---|---|---|
| Foundation | 0.49 / 0.54 / 0.40 | 0.60 |
| Data | 0.35 / 0.51 / 0.46 | 0.57 |
| Critical thinking | 0.48 / −0.01 / 0.11 | 0.28 |
| AI application | 0.36 / 0.51 / 0.45 | 0.58 |
| Ethics | 1.00 / — / 0.00 | 0.00 |
| Tools | 0.30 / −0.02 / 0.19 | 0.70 |
| Future of work | 0.68 / 0.39 / 0.24 | 0.84 |

F1 by level (mean of the group F1 where the level occurs): level 0 0.87, Basic 0.24, Intermediate 0.25,
Advanced 0.00 (Tier 0: 0.91, 0.49, 0.21, 0.00).

Confusion over all groups, mean per repeat (rows gold, columns predicted):

| Gold \ predicted | 0 | Basic | Intermediate | Advanced |
|---|---|---|---|---|
| 0 | 1,628 | 256 | 54 | 0 |
| Basic | 101 | 119 | 128 | 0 |
| Intermediate | 5 | 17 | 54 | 0 |
| Advanced | 0 | 1 | 3 | 0 |

By subgroup (macro-F1 learnable / QWK / MAE):

| Subgroup | CVs | XLM-R | Tier 0 |
|---|---|---|---|
| Train split | 299 | 0.47 / 0.32 / 0.26 | 0.56 / 0.52 / 0.14 |
| Validation split | 39 | 0.45 / 0.33 / 0.29 | 0.51 / 0.52 / 0.20 |
| English | 97 | 0.50 / 0.34 / 0.28 | 0.61 / 0.70 / 0.16 |
| Vietnamese | 240 | 0.42 / 0.31 / 0.26 | 0.54 / 0.47 / 0.14 |
| First sample | 218 | 0.45 / 0.30 / 0.22 | 0.56 / 0.60 / 0.11 |
| Second sample | 120 | 0.45 / 0.30 / 0.35 | 0.52 / 0.42 / 0.20 |

Confidence: the most confident half of the cells is 91% exact, all cells 76% (Tier 0: 97% and 86%).

### Ethical considerations

- **Data:** only de-identified text was used, and training ran on a local GPU; no CV text left the
  researcher's machines. The run outputs, which quote CV text in explanations, stay in a git-ignored folder.
- **Labels made by LLMs:** the gold labels come from two LLM annotators, with a person adjudicating their
  disagreements and reviewing the test set. The model learns their standard, not an expert's.
- **Errors fall one way.** Cells with no evidence are given a level 16% of the time, against 10% for Tier 0
  and 6% for Tier 1. A CV would be credited with competencies it does not show.
- **Role shortcut.** The model tends to give a CV one overall "AI profile". In one repeat, 27 of the 338 CVs
  get the same levels (Intermediate in Foundation, Data and AI application; Basic in Critical thinking, Tools
  and Future of work), a combination no gold label has. This is how it claims evidence in Critical thinking and
  Tools, which it cannot learn. Integrated Gradients was run on the main PhoBERT configuration, not on this
  one; there the words that weigh most are job titles ("Machine Learning Engineer", "Data Scientist") rather than
  described actions, the role shortcut that Tier 1 shows too.
- **Fairness** across background groups was not measured (see Factors).

### Caveats and recommendations

- These are development-set figures from cross-validation on 338 CVs, not from the locked test set.
- The data are small for fine-tuning. On the learning curve of the main PhoBERT configuration, learnable
  macro-F1 levels off after 75% of the training fold while QWK still rises a little; more labelled CVs would
  help somewhat, but nothing suggests they would reach Tier 3.
- The data are translated public resumes from the Ukrainian IT market. Results may not transfer to real
  Vietnamese student CVs. The English CVs are not the weak part: the model does no worse on them.
- Hyperparameters were fixed, not tuned, so the figures may not be the best this architecture could reach.
  Tuning them by nested cross-validation would multiply the 25 fine-tunes of a configuration by the number of
  settings and inner folds.
- The choice of this configuration over PhoBERT without class weights rests on a tie at two decimals. That
  configuration has a lower MAE (0.16) and false-evidence rate (0.04), but misses most Intermediate cells.
- **Recommendation:** do not use Tier 2 in AI-CAS on this data. Use Tier 3, with Tiers 1 and 0 as the
  fallback (§2.15), and revisit Tier 2 if a larger set of labelled real CVs becomes available.

## G.2 Datasheet of cvds-v2

See [cv-datasheet.md](cv-datasheet.md).

## G.3 Leakage and duplicate checks

Three kinds of leak could make the results look better than they are: the same CV, or the same person, on
both sides of a split; evaluation data shaping a model's rules, prompt or settings; and a model that has seen
the data before. `research/leakage.py` (configuration `leakage-cvds-v2.yaml`) checks the first two on the
text of all 394 CVs of cvds-v2, the 56 locked test CVs included. It never reads a label: each record is cut
down to its ID, text and provenance as it is read, no model sees the text, and no score is computed on the
test set. The project owner approved reading the test text for this purpose on 2026-12-19.

### G.3.1 Splits

A person's CVs, a resume and its translation, and near-duplicates (character 5-gram Jaccard ≥ 0.8 or TF-IDF word
cosine ≥ 0.9) form one group and share a split. Validation and test hold only human-written public resumes, the
20 pilot CVs that the guide's first rules were drawn from are kept out of test, and the test set is locked
(`splits.py`, Phase 4). On cvds-v2:

- `splits.check` finds 0 problems on the manifest and its lock; CI runs it on every committed manifest.
- The three split files and the text of every CV match the hashes in the manifest.
- Every leak group holds one CV: no two of the 394 profiles share a pseudonym, an origin or a near-duplicate
  cluster, and every profile was imported in one language only.

### G.3.2 Near-duplicates

The build compared the text as used, so a profile translated into Vietnamese and another kept in English could
not match. The check therefore also compares the de-identified English originals, rebuilt from the pinned
Djinni parquet; each matches the `source_sha256` recorded when it was imported. Phase 4 had planned an
embedding cosine for this; comparing the originals does the same job without a model, and the project owner
chose it on 2026-12-19. A third measure counts the sentences of at least 8 words two CVs share, to catch one
person's profiles posted under different roles.

| Pairs | Text | Jaccard: max / 99th percentile | Cosine: max / 99th percentile | Shared sentences: max |
|---|---|---|---|---|
| Test × development (18,928) | as used | 0.16 / 0.11 | 0.43 / 0.27 | 0 |
| Test × development | originals | 0.19 / 0.11 | 0.33 / 0.16 | 0 |
| Within development (56,953) | as used | 0.36 / 0.12 | 0.61 / 0.30 | 2 |
| Within development | originals | 0.36 / 0.12 | 0.58 / 0.17 | 2 |

- **Test against development: no duplicate.** No pair reaches the review thresholds (Jaccard 0.5, cosine 0.7,
  one shared sentence), far below the build's. The closest pairs, read in full, are different people in the
  same role, such as two project managers who describe their work in similar general terms.
- **Within development: probably one person with three profiles.** Two train CVs and one validation CV
  (`5fafdab6`, `7a1a6c30`, `70f48cea`), posted as a product manager, a business analyst and a project manager,
  name the same company and repeat the same sentences. They are too different overall for the build's
  thresholds (Jaccard at most 0.36, cosine at most 0.61). In three of the five repeats all three fall in
  different folds, so a model can train on one and be scored on another; their gold labels differ (all 0 for
  one, Basic or Intermediate in two or three groups for the others). Three CVs of 338 cannot move the results, and
  regrouping them would change the folds every tier used, so cvds-v2 keeps them as they are; the next dataset
  version should group them. The other pairs that share a sentence share boilerplate ("I have a profound and
  hands-on experience with:"), not a person.

### G.3.3 Examples in the Tier 3 prompt

The Tier 3 prompt carries the boundary rules of guide v4, with examples paraphrased from CVs and their levels;
the annotators' v4 prompts carry the same rules. Each of the 25 examples of at least four words was traced to
the CV with the most similar sentence among the originals, and the best matches were read. 23 have a clear
source CV; one is marked synthetic in the guide (a Slack bot) and one (a list of Coursera courses) matches
several CVs.

- **Three examples come from test CVs** (`d407037b`, `480486d9`, `d6280fd7`): models that predict customer
  default at a credit company (FOUNDATION 1), a brand mascot made with AI (TOOLS 1), and five user interviews
  (DATA 1). They entered the guide with the rules confirmed after the full run of 2026-12-06, which labelled the
  test CVs too; the test set was locked on 2026-12-12. The rule that kept the pilot CVs out of test did not
  cover examples drawn later. The prompt thus states the level of one passage in each of 3 of the 56 test CVs.
  The final comparison on the test set (Table 3.8) reports Tier 3 with and without these three CVs.
- **16 development CVs are sources** (8 of them pilot CVs), so Tier 3's development figures are partly in-sample,
  as Tier 0's are on the train split. On those 16 CVs Tier 3 zero-shot scores learnable macro-F1 0.93 and QWK
  0.93; on the other 322, 0.68 and 0.82, against 0.69 and 0.83 on all 338 (few-shot: 0.69 and 0.82 without
  them). Leaving them out changes no comparison between tiers.
- Tier 0's lexicon was written from the guide, the framework and the train split's gold spans, so it may hold
  cues from the three test examples; `user interviews?` is one candidate. Tiers 1 and 2 learn from the training
  folds only and never see the guide.

### G.3.4 Few-shot examples

The 11 distinct few-shot examples of the Tier 3 run `20261216T032953Z-89a9accf` are all development CVs, and none
is in the test part of the fold it is shown with.

### G.3.5 Choices made on development data

No choice was made on the test set. These were made on development data, and the thesis reports them:

- Tier 0's lexicon was written from the train split; its figures on train are in-sample, and the 39
  validation CVs are the fairest comparison with it.
- Tier 1 chose its features and parameters by nested cross-validation inside each outer fold.
- Tier 2's hyperparameters were fixed in advance. After the first full run, a defect (output biases that
  started at zero) was found from development-set results and fixed; the fix changed no setting.
- Tier 3's reasoning cap was set after a spot-check on 10 development CVs, before the full run. Its prompt was
  fixed before the full run.

### G.3.6 Overlap with what a model saw before

- The Tier 3 vendor neither annotated nor translated cvds-v2, and the runner refuses any model recorded as an
  annotator.
- The Djinni dataset has been public since 2024, so the Tier 3 LLM may have seen the English profiles while it
  was trained. It cannot have seen the labels, which were never published. Its QWK is the same on English and
  Vietnamese CVs (0.83 zero-shot); its learnable macro-F1 is higher on English (0.77 against 0.66), but so is
  Tier 0's (0.61 against 0.54), so English CVs are easier for every tier, not only for Tier 3. XLM-R (2019) and
  PhoBERT (2020) were released before the dataset.

### G.3.7 The locked test set

During development, no model read the test set. The development evaluation code loads train and validation only,
every run reports 338 documents, and `compare.py` refuses runs whose documents differ. Between the lock and the
opening, apart from rebuilding the dataset as cvds-v2, the leakage check is the only code that read the test text,
and it read no label.

The test set was opened once, on 2026-12-24, for the final comparison (Table 3.8). Hyperparameters, stacking
weights, temperatures, abstention thresholds and the choice of Tier 3 as the primary tier were fixed on the 338
development CVs before that; `cv-bundle-v1`, which holds the configuration of the primary and fallback tiers, was
created on 2026-12-23.
`eval_test.py` checks the document IDs and text hashes against the lock file before it runs. Tier 1, Tier 2 and
Branch E learn from development CVs only. Results are reported on all 56 CVs and on the 53 left without the three
prompt-example CVs (G.3.3).

No model or threshold was adjusted to the test results. `cv-bundle-v1.1` and `v1.2` use the fixed thresholds, and
their models learn from development CVs only.
