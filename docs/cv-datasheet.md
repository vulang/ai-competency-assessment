# Datasheet: Vietnamese AI-competency CV dataset (cvds-v2)

Format after Gebru et al., *Datasheets for Datasets*. Items in **[to fill]** are completed once the dataset is built (Phase 4 workflow, step 8); counts come from `iaa.py`, `eda.py` and the snapshot `manifest.json`.

## Motivation

- **Purpose:** to train and evaluate models that infer, from a CV, the level (0 – no evidence, Basic, Intermediate, Advanced) of seven AI-competency groups with evidence spans, for the thesis *Nghiên cứu phương pháp học máy trong đánh giá năng lực sử dụng AI* (v8.3).
- **Created by:** the thesis author (project owner) within the AI-CAS system, for a master's thesis in Computer Science at the Faculty of Information Technology, University of Science and Technology – The University of Danang, supervised by Assoc. Prof. Dr. Võ Trung Hùng.
- **Funding:** **[to fill]**

## Composition

- **Instances:** de-identified CV texts (one per uploaded file), with sections and offsets, quality flags, language summary, provenance, two LLM annotations, a person's adjudications, and the gold label with spans for each of the seven groups.
- **Sources** (thesis §2.4.1):
  - A: real CVs of IT students and graduates, given voluntarily with consent. **None could be collected for this version**;
  - B: public resumes. For this version, profiles from the Djinni Recruitment Dataset, English part (Drushchak & Romanyshyn, UNLP 2024; MIT licence; revision recorded in each document's provenance). They are anonymised profiles of IT candidates posted on djinni.co, a Ukrainian job platform, in 2020–2023. They were sampled by role (`public_resumes.py`, seed and quota in `sample.json`), with data and AI roles weighted up and up to half of each role mentioning AI. About 70% were translated into Vietnamese by an LLM, and the rest kept in English. B is the source of the validation and test sets. Two samples were drawn:
    - the first, of 280 profiles: Data Science 50, Data Analyst 25, Python 25, Data Engineer 20, JavaScript 20, Business Analyst 15, Java 15, Project Manager 15, QA 15, .NET 10, Design 10, DevOps 10, Lead 10, Marketing 10, Product Manager 10, QA Automation 10, HR 5 and Support 5; 144 of them mention AI. 202 were translated into Vietnamese by `openai/gpt-4.1` and 78 kept in English. 274 are Ready;
    - the second, of 120 longer profiles (at least 2,000 characters; median 2,519, against 915 in the first) that all mention AI, drawn to get more labels above level 0: Data Science 30, Python 15, Data Analyst 12, Lead 10, Product Manager 10, Project Manager 10, Data Engineer 8, Marketing 8, Business Analyst 6, Design 5, HR 3 and JavaScript 3. 83 were translated into Vietnamese by `openai/gpt-4.1` and 37 kept in English. All 120 are Ready.

    394 profiles are Ready and labelled;
  - C: job postings, for the dictionary and pretraining, never labelled; none in cvds-v2;
  - D: synthetic CVs written by an LLM for target levels, for training only; none in cvds-v2.
- **Labels:** 7 groups × levels 0–3 (`cv-v1` framework, annotation guide `cv-guide-v4`). Every level 1–3 has at least one span with an indicator code. Level 0 means insufficient evidence in the CV, not low ability.
- **Label distribution, level-0 rate, spans per label** (`iaa.py` on the export of 2026-12-13, 394 CVs, 2,758 groups): level-0 rate 0.83; 479 labels above 0 (379 Basic, 92 Intermediate, 8 Advanced), with 2.29 spans per label. By group, Basic / Intermediate / Advanced: FOUNDATION 67 / 37 / 1, DATA 140 / 22 / 3, CRITICAL_THINKING 7 / 1 / 0, APPLICATION 100 / 30 / 3, ETHICS 0 / 0 / 0, TOOLS 11 / 2 / 0, FUTURE_OF_WORK 54 / 0 / 1. CRITICAL_THINKING and ETHICS have too few labels above 0 to learn from. The test set holds 31 Basic, 16 Intermediate and 4 Advanced labels; all four Advanced labels come from two of its CVs.
- **Splits:**
  - a person's CVs, and near-duplicates of each other, share a split;
  - validation and test hold only human-written, non-synthetic sources: A and B for this version (`policy.eval_sources` in the manifest);
  - a public resume and any translation of it share a split (provenance `origin`);
  - the test set is locked (`test.lock.json`).

  299 train, 39 validation and 56 test CVs, all from source B; the 20 pilot CVs are kept out of test (`policy.not_in_test`). The test set was locked on 2026-12-12 for cvds-v1, and cvds-v2 keeps it: the second sample went to train (104) and validation (16) only. Training and validation therefore mix two sampling schemes, while the test set comes from the first sample alone, which has shorter profiles and fewer that mention AI.
- **Excluded:** CVs flagged by preprocessing (NeedsReview), failed uploads, and CVs without complete gold labels. For this version: 6 public profiles flagged `too_short`, excluded by the project owner after quality review.
- **Sensitive data:** removed before storage in the analysis schema: names, e-mails, phones, URLs, ID numbers, dates of birth, addresses, demographic fields. These are replaced by tokens such as `[NAME]`. Institution and company names are kept, with their spans, for the proxy analysis of §1.3.4.

## Collection

- **Process:** participants upload PDF or DOCX at `/candidate/cv` after consenting to a published form ([Appendix C](appendix-c-v1.md)); none did for this version. Public profiles are de-identified with the analysis pipeline before an LLM translates them. They are then rendered as DOCX and imported as source B with provenance: dataset, revision, licence, record ID, language, and translator model and prompt version. Imports of B/C/D go through the same preprocessing (`pp-v1`).
- **Period:** profiles posted on Djinni in 2020–2023; first sample drawn and translated on 2026-12-05, second on 2026-12-12; all 394 annotated by the LLMs under guide v4 on 2026-12-13 (the first sample earlier under v1–v3, from 2026-12-05); adjudicated from 2026-12-05 to 2026-12-13; test set reviewed from 2026-12-09 to 2026-12-12.
- **Consent and withdrawal:**
  - withdrawal deletes the participant's CVs, annotations and account link;
  - participants' original files, replaced values and account link are deleted 6 months after upload (`consent-v1`); the files of imported documents (B, C, D) are deleted after 24 months;
  - participants' CVs are never sent to a third-party AI service, not even as de-identified text, so the LLM annotators are not used for source A.

## Preprocessing and labelling

- **Preprocessing:** text extraction (pdfplumber/pypdfium2, python-docx, Tesseract `vie+eng`), Unicode NFC and tone-mark normalisation, sectioning, de-identification, quality flags (Phase 3). PII recall on real CVs: not measured for cvds-v2, which has no real CVs. The public profiles were anonymised by their publisher and pass through the same de-identification.
- **Annotators:** two LLMs, independent by model and prompt. A: `gemini-4-hydrogen`, prompt `rubric-v4`, temperature 0. B: `qwen4-35b-a3b-q4kxl-ple-q8` served with llama.cpp, prompt `evidence-v4`, temperature 0, seed 7. The endpoint of each run is recorded in the audit log.
- **Adjudication:** a person decides the cases set out in Phase 4 → Decisions:
  - levels two or more apart;
  - 0 vs evidence;
  - level 1–3 without a span;
  - invalid labels.

  Adjacent non-zero levels take the lower one. A person reviews all seven groups of every test CV. For cvds-v1 the project owner reviewed the test set with an AI-drafted suggestion in view for every group, and 182 of its 392 groups, where both annotators and the suggestion gave 0 to every group of the CV, were confirmed in one batch; the review changed 26 levels, 18 of them labels both annotators agreed on. Five of the review's labels broke the guide's indicator rule and were then corrected (reason `correction`): three lowered to the highest level their spans cite, and two kept with one span re-tagged at their level. The project owner is the only adjudicator. Under guide v3, 62 of the 1,918 groups (3%), in 18% of the CVs, needed a person; in all of them one annotator gave 0 and the other found evidence. Across the pilot, the held-out batch and the full run, 72 groups were decided by a person, and 11 agreed labels were corrected under the four rules confirmed after the full run. An AI assistant drafted the 54 decisions of the full run, which were saved unchanged. A person's decisions carry over between guide versions. Under guide v4, 107 of the 2,758 groups (4%), in 21% of the CVs, differed in a way that needs a person; the 81 not already decided were adjudicated by the project owner, who also changed three earlier decisions, two of them on test CVs, to follow v4. 90 decisions were saved under v4, and 4 of them carry a note.
- **Agreement:** QWK per group, Krippendorff α (ordinal), level-0 agreement between the two LLM annotators. Under guide v4, on all 394 CVs: Krippendorff α 0.86 (95% CI 0.83–0.89), level-0 vs evidence agreement 0.96 (κ 0.86), span token F1 0.72; QWK FOUNDATION 0.84, DATA 0.83, CRITICAL_THINKING 0.54, APPLICATION 0.83, ETHICS 1.00, TOOLS 0.87, FUTURE_OF_WORK 0.92. These figures are in-sample: v4's rules were drawn from these CVs. The last out-of-sample figure is for guide v3, on the 254 CVs outside the pilot: Krippendorff α 0.82 (95% CI 0.77–0.86), level-0 vs evidence agreement 0.97 (κ 0.81), span token F1 0.73. QWK per group: FOUNDATION 0.79, DATA 0.82, CRITICAL_THINKING 0.00, APPLICATION 0.83, ETHICS 1.00, TOOLS 0.84, FUTURE_OF_WORK 0.57; the values for CRITICAL_THINKING, ETHICS and FUTURE_OF_WORK rest on almost no labels above 0 and say little. This is model–model agreement, not human inter-annotator agreement.

## Uses

- **Intended:** training and evaluating the Tier 0–3 models and the evidence branch of the thesis; analysing label quality.
- **Not intended:**
  - hiring or admission decisions about the people in the dataset;
  - inferring ability from level 0;
  - any use that re-identifies participants.
- **Known risks:**
  - LLM-made labels may favour LLM classifiers (mitigated by human review of the test set);
  - shortcut words: on train and validation, the vocabulary of non-AI roles (`qa`, `ui`, `react`, `scrum`, `jira`) predicts level 0 in FOUNDATION, APPLICATION and FUTURE_OF_WORK, a result of sampling by role; in DATA a few rare words (`azerbaijan`, `đức`, each in 7 CVs) point to level 1, likely small-sample noise (`eda.py`);
  - the second sample was chosen for length and AI terms and entered training and validation only, so a model may meet a different mix in test than in training;
  - the evaluation data are not real Vietnamese student CVs (the supervisor accepted this on 2026-12-13, with the limitation stated in Chapter 3):
    - Djinni profiles are shorter and less structured than CVs;
    - they reflect the Ukrainian IT market;
    - most are machine-translated, which may smooth wording and move evidence.

    Results may not transfer to real Vietnamese CVs;
  - sampling by role and AI mention changes the level distribution compared with the full platform;
  - the translator, the annotators and later models may share an LLM's style, so the translator should be a different model from the annotators'.

## Distribution and maintenance

- **Access:** not distributed. The text stays in the project's database and in `data/cv-private/` on the researcher's machine. Only manifests and locks (IDs and hashes, no text) are committed.
- **Versioning:**
  - a new dataset version follows a change of framework, guideline or preprocessing version, or a re-lock;
  - the test set of a version never changes;
  - withdrawn CVs are listed in later manifests.
  - cvds-v1 (2026-12-12): 274 CVs under guide v3, 195 / 23 / 56. cvds-v2 (2026-12-13): 394 CVs under guide v4, the same locked test set.
- **Contact:** **[to fill]**
