# CV dataset manifests

One directory per dataset version (`cvds-v1`, …), holding only what may be committed:

- `manifest.json` — document IDs, pseudonyms, sources, splits, text hashes and near-duplicate clusters; **no CV text**;
- `test.lock.json` — the locked test set (IDs and a hash of their texts).

Build them with `python -m cv_analyzer.research.splits build EXPORT.jsonl --out data/cv-private/<version>`,
then copy these two files here. Without real CVs, add `--eval-sources A,B` so public resumes form the
validation and test sets; the manifest and lock record that policy. The export and the split JSONL files contain CV text and stay in the
git-ignored `data/cv-private/`. CI runs `splits check` on every manifest in this directory.
See [the datasheet](../../docs/cv-datasheet.md) and [Phase 4 notes](../../docs/phase-4-progress.md).
