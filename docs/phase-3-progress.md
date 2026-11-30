# Phase 3 — CV intake, preprocessing and de-identification

Status: complete on 2026-11-30, with one criterion deferred by the project owner:

- **Real-CV PII recall deferred to Phase 4.** No real CVs exist yet, so the 50-CV run and the PII recall below come from synthetic CVs. The project owner decided on 2026-11-30 to close Phase 3 on these results and measure recall on at least 30 real, hand-labelled CVs in Phase 4, when source-A CVs are collected and before any of them is annotated or used for training. If recall on real CVs is below 0.98, the detector is fixed and `preprocessing_version` is raised before labelling continues.
- **Consent form published per deployment.** The project owner completes the placeholders of `consent-v1-draft` ([Appendix C draft](appendix-c-draft.md)) and publishes the form at `/admin/cv` with the approver's name; the API stores the approval with the form. The repository ships only the draft, so a new deployment accepts no uploads until its owner publishes a form.
- **Verification:** all local checks pass, including Compose acceptance on 2026-11-05. All four [hosted CI jobs](https://github.com/vulang/ai-competency-assessment/actions/runs/46387136260) passed for commit `e1f96bb`, including the 50-CV synthetic gate and Compose acceptance.

## Decisions

- **PII vault: a separate `vault` schema in the main PostgreSQL database.** It has its own `VaultDbContext`, migrations and migration-history table. The project owner chose this on 2026-11-04 (roadmap §8.2 item 6).
  - Separation is enforced in code: analysis code has no mapping to vault tables, and no API returns vault data apart from a participant's own file names.
  - A deployment that gives annotation or research tools direct database access should use a PostgreSQL role without rights on `vault`.
- **Retention: 24 months from upload.** The original file and its replaced values are deleted 24 months after upload.
  - When a participant has no original left, the account ↔ pseudonym link is deleted too, so the remaining de-identified text is anonymous.
  - De-identified text is kept for the research unless the participant withdraws.
  - Edge case: if that participant uploads again later, they get a new pseudonym. Phase 4 near-duplicate checks still catch the same person across splits.
- **Synthetic fixtures for now; real CVs later.** The generator, the evaluation and the gold format are ready for real labelled CVs.
- **Permissive libraries.** pdfplumber/pdfminer.six (MIT) and pypdfium2 (Apache/BSD) are used instead of PyMuPDF (AGPL). Tesseract `vie+eng` handles OCR, and underthesea (Apache-2.0) provides Vietnamese NER. These libraries are pinned exactly, because upgrading one is a preprocessing change.
- **Institution names are kept** in the de-identified text. Their spans are stored, so the §1.3.4 proxy check can mask schools or companies (`mask_institutions`) without reprocessing.
- **Referees are third parties.** Their names, phones and e-mail addresses are removed like the candidate's own.
- **Demographic fields are replaced.** Gender, marital status, religion, ethnicity and nationality become `[DEMOGRAPHIC]`. They are not competency evidence, and §1.3.4 rules out sensitive features.
- **One tone-mark convention.** "hoà/thuỷ" become "hòa/thủy", so a word has one spelling in training and inference.
- **The processing queue is the database.** Pending rows in `cv_documents` are the queue, so work survives restarts and needs no RabbitMQ yet. Phase 8 can move heavy inference to a broker.

## What changed

### cv-analyzer service (`src/cv_analyzer/`)

This FastAPI service is stateless: it stores nothing and never logs document content.

- **`POST /preprocess`** takes a PDF or DOCX and returns two parts that must be stored apart:
  - `document`: de-identified text, sections with offsets, languages, institution spans, quality flags, extraction metadata, counts of replaced values, and `preprocessing_version`.
  - `vault`: the replaced values with their token offsets.
- **`preprocessing/`** is shared by the service and `research/` (thesis §1.4.2). Its version is `pp-v1`. A golden test fails when output changes while the version stays the same.
- **`research/synthetic.py`** generates synthetic CVs with gold PII and section labels:
  - formats: text PDF (one-column and sidebar), scanned PDF, and DOCX (plain, page header, layout table, text box);
  - its own name lists, including names outside the detector's gazetteer, diacritic-free and upper-case names, and given-name-first order.
- **`research/evaluate.py`** scores a labelled corpus, locally or through the service URL. It reports recall and precision per PII type, must-keep terms, section order and quality flags, and with `--min-recall` it can fail a CI run.

| Stage | Method |
| --- | --- |
| Type check | Bytes, not file name: `%PDF-` header, or a ZIP containing `word/document.xml`. Macro-enabled Word files are rejected. Limits: 10 MB, 10 pages, and a bound on unzipped DOCX size. |
| PDF text | pdfplumber words grouped into rows. A vertical gutter is the least-crossed vertical gap that has several wide rows on both sides, so a full-width name above a sidebar does not hide it. Rows are then read column by column within bands between full-width rows. |
| OCR | A page with fewer than 20 characters and an image is rendered at 300 dpi and read by Tesseract (`vie+eng`, `--psm 3`). The engine version is recorded. |
| DOCX text | Body in document order, tables, text boxes (the `mc:Fallback` duplicate is skipped) and the first page header. Deleted revisions, field codes and images are skipped. Short table rows are joined with ` \| `; layout tables are read cell by cell. |
| Normalisation | NFC, one tone placement, look-alike Đ, ligatures, Word bullet glyphs, invisible characters and whitespace. Case is kept, and tool names are never translated or stemmed. |
| De-identification | See below. Headings are never replaced. |
| Sections | A lexicon of Vietnamese and English headings, matched without case or diacritics, allowing numbering, a trailing colon or a joined qualifier ("Kỹ năng & Công cụ"). "Label: value" lines stay content, so "Công nghệ: PyTorch" inside a project is not a Skills heading. Labels: HEADER, PERSONAL, SUMMARY, EDUCATION, EXPERIENCE, PROJECTS, SKILLS, CERTIFICATIONS, ACTIVITIES, AWARDS, RESEARCH, LANGUAGES, INTERESTS, REFERENCES. |
| Language | Per paragraph and section: `vi`, `en`, `mixed` or `und`, using Vietnamese letters and tone marks and English function words. A list of tool names is `und`. |
| Institutions | School and company spans: Vietnamese trigger words up to the end of the phrase, and English "… University" / "University of …" / "… JSC/Corp/Ltd". |

**PII detection** favours recall. Overlapping detections are merged, and the span takes the type of the most specific detector.

| Type | Detectors |
| --- | --- |
| NAME | Labelled fields ("Họ tên:", "Người tham chiếu:", "Mentor:"); titles (TS., ThS., PGS.TS., Dr., Mr.); honorifics in personal and reference sections; the first title-case line of the CV; a gazetteer of Vietnamese surnames and given names, with or without diacritics and in either order, extended over rare further given names; underthesea NER (not on upper-case lines, and filtered against organisation words and field labels); every other occurrence of a detected name, including reordered and diacritic-free forms. Streets, schools and places named after people (Lê Lợi, Tôn Đức Thắng, TP. Hồ Chí Minh) are excluded. |
| EMAIL, URL | Address patterns, including "(at)" spellings; URLs, profile domains, bare domains (not .io/.net/.ai, which tool names use) and social handles in the contact block. |
| PHONE | Vietnamese mobile and landline numbers, +84, international numbers and labelled numbers, in any grouping. Year ranges and amounts are rejected. |
| ID_NUMBER | 12-digit CCCD numbers, and labelled CCCD/CMND, student ID, passport, tax code and bank account numbers. |
| DOB | Labelled birth dates and ages, and full dates in the contact block. Employment dates such as 01/2023 – 06/2024 are kept. |
| ADDRESS | Labelled addresses, and contact-block segments with administrative words (phường, quận, Q.1, TP.HCM) or a city name. |
| DEMOGRAPHIC | Labelled gender, marital status, religion, ethnicity and nationality. |

Finally, every replaced identifier (e-mail, phone, URL, ID number, multi-word name) is searched for elsewhere in the text, on word boundaries, so no replaced value survives. The backend checks this again before storing.

**Quality flags.** These flags block automatic inference; the document is stored as `NeedsReview` (thesis §2.5):

- `empty_text`
- `too_short` (fewer than 300 characters)
- `high_noise` (more than 2% replacement, private-use or `(cid:n)` glyphs, or mojibake)
- `legacy_encoding` (TCVN3/VNI text read as Latin-1)
- `low_ocr_confidence` (mean below 65)
- `ocr_unavailable`

Warnings that do not block: `ocr_used`, `multi_column`, `text_boxes`, `layout_tables`, `no_sections`, `truncated`.

### Storage and processing (backend)

- **Analysis schema.**
  - `cv_documents` holds the pseudonym, source A–D, `is_synthetic`, status, format, `preprocessing_version`, text, sections, quality flags and metrics, languages, institutions, extraction metadata and PII counts. It has no file name, account or PII.
  - `cv_consent_forms` holds versioned Vietnamese and English text, the retention period, the required confirmations and the approver.
  - Constraints:
    - synthetic documents can only be source D;
    - Ready and NeedsReview rows need text and a preprocessing version;
    - automatic inference is allowed only for Ready rows;
    - at most one consent form is active, and a draft cannot be active.
- **Vault schema.**
  - `cv_subjects`: account ↔ pseudonym.
  - `cv_consents`: version, confirmed statements, a hash of the text shown, retention period and withdrawal time.
  - `cv_files`: object key, original file name, size, hash and purge date.
  - `cv_pii_entities`: type, token offsets and value.
  - `cv_audit_log`: append-only. A trigger refuses UPDATE, DELETE and TRUNCATE.
- **Raw files** go to the private MinIO bucket `cv-raw` under `{pseudonym}/{document}`, so file names never appear in keys.
- **Processing.** The upload stores the original, the vault record and a Pending analysis row, then wakes `CvProcessingWorker`.
  - The worker claims a row with an optimistic status check and calls cv-analyzer.
  - It writes replaced values to the vault, then the document.
  - Before storing, it checks that every token sits at its offset and that no identifier remains. Otherwise the document fails with `invalid_analyzer_output` or `pii_residue`, and no text is stored.
  - Transient analyzer errors are retried up to three times. Rows stuck in Processing are retried after 10 minutes.
- **`CvRetentionWorker`** runs hourly. It deletes originals and replaced values whose retention has ended, unlinks participants with no originals left, and removes what failed uploads left behind.
- **Logging.** CV-related log messages carry IDs and error types only, never exception text, which may quote content.

### Consent, deletion, withdrawal and audit

- **Consent comes before upload.** Uploading requires consent to the active form version, with every statement confirmed. A new form version asks for consent again before the next upload.
- **Deleting a CV** removes its original, replaced values and analysis row. **Withdrawing consent** removes every CV of the participant and the account link, and the consent record keeps the withdrawal time.
- **Audit.** Every read and write is logged with its purpose: upload, preprocess, list, read, delete, withdraw, retention purge, unlink, reprocess and consent.
  - Staff must give a purpose to list or read CVs: quality review, annotation, research analysis or data management.
  - A participant acting on their own data is logged as `subject`, without an account ID, so the log keeps no account ↔ pseudonym link after unlinking.

### API

| Endpoint | Who | Purpose |
| --- | --- | --- |
| `GET/POST /api/cv/consent`, `POST /api/cv/consent/withdraw` | Signed-in user | Active form (rendered), consent status, give or withdraw consent |
| `POST /api/cv` | Signed-in user | Upload (multipart `file`). Errors: 409 without consent, 413 over the limit, 415 not PDF/DOCX, 409 duplicate or more than 10 CVs |
| `GET /api/cv`, `GET /api/cv/{id}/status`, `GET /api/cv/{id}`, `DELETE /api/cv/{id}` | Owner | List, poll, de-identified result, delete |
| `GET /api/admin/cv/summary` | Admin | Counts by status, source, version and flag |
| `GET /api/admin/cv/documents[/{id}]?purpose=` | Admin | De-identified CVs; the purpose is required and audited |
| `POST /api/admin/cv/documents/{id}/reprocess` | Admin | Preprocess again, e.g. after a new `pp` version |
| `GET /api/admin/cv/audit` | Admin | Audit trail |
| `GET/POST/PUT /api/admin/cv/consent-forms`, `POST …/{version}/publish` | Admin | Draft and publish consent forms. Publishing requires an approver and no remaining placeholders |

### UI

- **`/candidate/cv`** (linked from the candidate home page):
  - the consent form in Vietnamese or English, with every statement to confirm;
  - upload, and processing status with plain-language flags and errors;
  - the de-identified text by section, with replacement tokens highlighted, so participants can check what is kept;
  - delete a CV, or withdraw consent.
- **`/admin/cv`** (sidebar "CV intake"):
  - summary counts;
  - a document list and viewer gated by purpose, with quality flags, PII counts and reprocessing;
  - the audit log;
  - the consent-form editor, and publishing with a recorded approver.

## Evaluation on synthetic CVs (development check)

Command: `python -m cv_analyzer.research.synthetic --out DIR --count 50` (seed 7), then `python -m cv_analyzer.research.evaluate DIR --min-recall 0.98`. CI runs the same gate.

The figures below hold for PDFs rendered in DejaVu Sans (as on CI) and in Arial Unicode, and for Tesseract's standard (`tessdata`, the Debian/Ubuntu packages used by CI and the Docker image) and fast (`tessdata_fast`) Vietnamese and English models. They were checked with Tesseract 5.5.2 locally and 5.5.0 in the cv-analyzer image; CI runs Ubuntu's build.

The corpus has 50 CVs:

- 15 text PDFs (8 one-column, 7 sidebar);
- 7 scanned PDFs;
- 28 DOCX files, 7 each with a page header, a layout table and a text box, and 7 plain.

The language mix of Vietnamese, English and mixed CVs, the heading styles, the name forms and the phone/date formats are all varied.

| Type | Entities | Recall | Precision of replacements |
| --- | --- | --- | --- |
| NAME (50 candidates, 30 referees) | 80 | 1.00 | 1.00 |
| EMAIL | 80 | 1.00 | 1.00 |
| PHONE | 80 | 1.00 | 1.00 |
| URL | 50 | 1.00 | 1.00 |
| ADDRESS | 50 | 1.00 | 1.00 |
| DOB | 50 | 1.00 | 1.00 |
| ID_NUMBER | 32 | 1.00 | 1.00 |

Other results:

- **Replacements:** 422 in total, none matching no gold value.
- **Kept terms:** tool names and schools named after people survived in every case (keep rate 1.00). A missing term counts against the keep rate only when a replacement overlaps it; one lost to an OCR misreading is listed separately (`keep_misread`: "Power BI" read as "Power Bl" in 2 scans with the standard models).
- **Sections:** the order was exactly right in all 50 CVs.
- **Flags:** all 7 sidebar PDFs were flagged `multi_column` and read column by column; all 7 scans were OCR'd.
- **Automatic inference:** refused for none of them.
- **Mean time per CV:** 0.04 s (DOCX), 0.3 s (text PDF), 1.2 s (scanned page).

These figures are an upper bound, not a thesis result: the synthetic CVs come from templates written alongside the detector, and their layouts are simpler than real CVs. Early runs found real defects, which were fixed before these figures:

- an upper-case heading mistaken for a name by NER and then propagated;
- "QUÁ TRÌNH CÔNG TÁC" matching surname + given name;
- a referee's company tagged as a person;
- rare given names left partly visible;
- sidebar layouts missed when a full-width contact line crossed the gutter.
- with the wider DejaVu font (found by the first CI run): a sidebar heading wrapped onto two lines ("KỸ NĂNG CHUYÊN" / "MÔN"), long sidebar lines merged with the main column, and a wrapped sentence's last word ("training.") taken for a heading;
- with the standard OCR models: bullets read as "s", "se", "¢" or "*" hid a heading, "@" read as "(@" and labels that lost a diacritic ("Địa chi") let an email and an address through. A line's first word becomes "•" when it is a lone symbol, a lone "s", "e" or "o", or one or two letters read with confidence below 85; the email pattern accepts the stray bracket, and field labels are matched without diacritics.

### Evaluating real CVs

Put the files and a `gold.jsonl` in `data/cv-private/` (git-ignored); the format is in the `research/evaluate.py` docstring. Each entry lists PII values with *probes*, the strings that must not survive, and optionally section labels and must-keep terms. Then run:

```bash
PYTHONPATH=src .venv/bin/python -m cv_analyzer.research.evaluate data/cv-private --min-recall 0.98 --report /tmp/cv-report.json
```

The report's `leaks` list quotes probes, so keep it outside the repository. For the 50-CV acceptance through the system, upload the files at `/candidate/cv` (or with the stack smoke script's helpers), then read `/admin/cv`.

## Verification

- **Python.** `pytest -q` passes 104 tests, 72 of them for cv-analyzer:
  - normalisation, sections, language and PII cases, including terms that must survive;
  - DOCX text boxes, headers, layout tables, deleted revisions and field codes;
  - sidebar and one-column PDFs, and OCR of a scanned PDF;
  - rejected inputs and quality flags;
  - determinism, and the `pp-v1` golden digests;
  - document/vault separation, institution masking, the API, and the synthetic-corpus gate.

  `ruff` passes.
- **Backend.** `dotnet test` passes 80 tests. Four new Testcontainers tests use a fake analyzer and an in-memory file store; they cover:
  - consent publication rules, upload validation, processing to Ready and NeedsReview, analyzer rejection, residue refusal and reprocessing;
  - isolation between candidates, the admin purpose requirement and the audit entries;
  - no CV name, e-mail or file name in any `public` table or in any log line, all present in the vault;
  - an audit-log update refused by the trigger;
  - deletion, withdrawal, re-consent and the retention purge with unlinking.

  Unit tests cover file-type detection, the analyzer-output guard, and Appendix C matching the seeded form.
- **Frontend.** `npm run lint`, `npm test` (19 tests, 4 new) and `npm run build` pass.
- **Schema.** `scripts/verify-schema.sh` passes. It applies the vault script twice and checks:
  - the consent seed and its sequence;
  - CV constraints, the PII type check and the subject foreign key;
  - one active consent per form version, with withdrawn history allowed;
  - the append-only audit log;
  - the separate vault migration history;
  - a clean upgrade of a Phase 2 database.

  `db/schema.sql` was regenerated, and `db/vault-schema.sql` was added.
- **Compose.** `scripts/verify-stack.sh` now also:
  - publishes a test consent form;
  - uploads a Vietnamese DOCX and a text PDF through the API to the real cv-analyzer and MinIO;
  - checks the de-identified results;
  - checks that the CVs' identifying values appear only in the `vault` schema and the `cv-raw` bucket, not in any `public` table or in the api/cv-analyzer logs.

  Passed locally on 2026-11-05: both CVs reached Ready through the real services, and the PII scans found the identifying values only in the vault and the bucket.

## Still to do

1. **Publish the consent form** in each deployment that collects CVs: fill in the placeholders at `/admin/cv` → Consent forms, then publish with the approver's name. Copy the published text into Appendix C of the thesis.
2. **Phase 4, before labelling:** collect and hand-label at least 30 real CVs for PII recall, and run the 50-CV acceptance (text PDF, scanned PDF, DOCX) through the system. Report the real recall and section accuracy here and in Chapter 3.
3. **Production hardening:**
   - a MinIO user limited to `cv-raw`, instead of the development root account;
   - a PostgreSQL role without `vault` rights for analysis tools;
   - encryption at rest for the bucket and the vault;
   - TLS between services.
