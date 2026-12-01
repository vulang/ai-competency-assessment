# Datasheet: Vietnamese AI-competency CV dataset (cvds-v1)

Format after Gebru et al., *Datasheets for Datasets*. Items in **[to fill]** are completed once the dataset is built (Phase 4 workflow, step 8); counts come from `iaa.py`, `eda.py` and the snapshot `manifest.json`.

## Motivation

- **Purpose:** to train and evaluate models that infer, from a CV, the level (0 – no evidence, Basic, Intermediate, Advanced) of seven AI-competency groups with evidence spans, for the thesis *Nghiên cứu phương pháp học máy trong đánh giá năng lực sử dụng AI* (v8.1).
- **Created by:** the thesis author (project owner) within the AI-CAS system. **[to fill: institution, supervisor]**
- **Funding:** **[to fill]**

## Composition

- **Instances:** de-identified CV texts (one per uploaded file), with sections and offsets, quality flags, language summary, provenance, two LLM annotations, a person's adjudications, and the gold label with spans for each of the seven groups.
- **Sources** (thesis §2.4.1):
  - A: real CVs of IT students and graduates, given voluntarily with consent; **[to fill: n]**;
  - B: public resumes, licence-checked, for training only; **[to fill: n, datasets, licences]**;
  - C: job postings, for the dictionary and pretraining, never labelled; **[to fill]**;
  - D: synthetic CVs written by an LLM for target levels, for training only; **[to fill: n, model]**.
- **Labels:** 7 groups × levels 0–3 (`cv-v1` framework, annotation guide `cv-guide-v1`). Every level 1–3 has at least one span with an indicator code. Level 0 means insufficient evidence in the CV, not low ability.
- **Label distribution, level-0 rate, spans per label:** **[to fill from Table 3.2]**
- **Splits:**
  - a person's CVs, and near-duplicates of each other, share a split;
  - validation and test hold only source A;
  - the test set is locked (`test.lock.json`).

  **[to fill: counts per split and source]**
- **Excluded:** CVs flagged by preprocessing (NeedsReview), failed uploads, and CVs without complete gold labels. **[to fill: counts by reason]**
- **Sensitive data:** removed before storage in the analysis schema: names, e-mails, phones, URLs, ID numbers, dates of birth, addresses, demographic fields. These are replaced by tokens such as `[NAME]`. Institution and company names are kept, with their spans, for the proxy analysis of §1.3.4.

## Collection

- **Process:** participants upload PDF or DOCX at `/candidate/cv` after consenting to a published form (Appendix C). Imports of B/C/D go through the same preprocessing (`pp-v1`).
- **Period:** **[to fill]**
- **Consent and withdrawal:**
  - withdrawal deletes the participant's CVs, annotations and account link;
  - original files and replaced values are deleted 24 months after upload.

## Preprocessing and labelling

- **Preprocessing:** text extraction (pdfplumber/pypdfium2, python-docx, Tesseract `vie+eng`), Unicode NFC and tone-mark normalisation, sectioning, de-identification, quality flags (Phase 3). PII recall on real CVs: **[to fill: n CVs, recall by type]**.
- **Annotators:** two LLMs, independent by model or prompt. **[to fill: models, prompt versions, endpoint, temperature]**
- **Adjudication:** a person decides the cases set out in Phase 4 → Decisions:
  - levels two or more apart;
  - 0 vs evidence;
  - level 1–3 without a span;
  - invalid labels.

  Adjacent non-zero levels take the lower one. A person reviews all seven groups of every test CV. **[to fill: adjudicator(s), adjudication rate, corrections of agreed labels]**
- **Agreement:** QWK per group, Krippendorff α (ordinal), level-0 agreement between the two LLM annotators. **[to fill]** This is model–model agreement, not human inter-annotator agreement.

## Uses

- **Intended:** training and evaluating the Tier 0–3 models and the evidence branch of the thesis; analysing label quality.
- **Not intended:**
  - hiring or admission decisions about the people in the dataset;
  - inferring ability from level 0;
  - any use that re-identifies participants.
- **Known risks:**
  - LLM-made labels may favour LLM classifiers (mitigated by human review of the test set);
  - shortcut words (see `eda.py`);
  - a skew towards students of the participating institutions.

## Distribution and maintenance

- **Access:** not distributed. The text stays in the project's database and in `data/cv-private/` on the researcher's machine. Only manifests and locks (IDs and hashes, no text) are committed.
- **Versioning:**
  - a new dataset version follows a change of framework, guideline or preprocessing version, or a re-lock;
  - the test set of a version never changes;
  - withdrawn CVs are listed in later manifests.
- **Contact:** **[to fill]**
