"""Source B: public resumes, most of them translated into Vietnamese by an LLM (thesis §2.4.1).

Real CVs (source A) cannot be collected for this thesis, so human-written public resumes take their
place in validation and test (splits.py build --eval-sources A,B). The source is the Djinni
Recruitment Dataset, English part: anonymised profiles of IT candidates posted on djinni.co in
2020-2023, MIT licence (Drushchak & Romanyshyn, UNLP 2024, https://aclanthology.org/2024.unlp-1.2).

sample     Downloads the dataset's parquet file once, pinned to the current revision and cached, and
           keeps profiles by primary keyword (role) quota. Within a role, up to --ai-share of the
           profiles mention AI, so levels 1-3 are not too rare; the rest are drawn without looking at
           AI terms. Profiles are ranked by a seeded hash of their ID, so the same seed and revision
           always draw the same profiles. --exclude skips the profiles of earlier samples, and
           --min-chars keeps only longer profiles, for a second sample that adds evidence-rich profiles.
           Needs pyarrow (requirements-dev.txt); set HF_TOKEN if the download is rate-limited.
translate  For each sampled profile, de-identifies the text with the analysis pipeline, then keeps it
           in English (--english-share of the profiles, chosen by seeded hash) or has an LLM translate
           it into Vietnamese without adding or dropping content. Each profile becomes one DOCX,
           optionally imported as source B with its provenance. The original and its translation are
           never both imported; the provenance "origin" keeps any later copy in the same split.
           Profiles already in provenance.jsonl are skipped, so a run can be stopped and resumed.
           Roles take turns, so --limit N (stop after N new profiles, to read a few translations
           first) covers every role; a later run with --upload imports those from their saved DOCX
           before it carries on.

Configure the translator like the annotators: CV_TRANSLATE_BASE_URL / CV_TRANSLATE_MODEL /
CV_TRANSLATE_API_KEY, falling back to CV_LLM_*. Use a model other than the two annotators'.

Usage:
  python -m cv_analyzer.research.public_resumes sample --out DIR [--seed 13] [--quota "Data Science=60,..."]
         [--ai-share 0.5] [--min-chars 400] [--exclude EARLIER/sample.jsonl ...]
  python -m cv_analyzer.research.public_resumes translate --out DIR [--english-share 0.3] [--limit N]
         [--upload http://localhost:5080 --token TOKEN]
"""
import argparse
import hashlib
import io
import itertools
import json
import math
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

from ..annotation.guard import residual_identifiers
from ..annotation.llm import AnnotatorProfile, LlmUnavailable, complete
from ..preprocessing import preprocess_text
from .dataset import file_sha256
from .synthetic_llm import upload

DATASET = "lang-uk/recruitment-dataset-candidate-profiles-english"
DATASET_INFO = {"dataset": DATASET, "licence": "MIT", "citation": "Drushchak & Romanyshyn (2024), UNLP @ LREC-COLING",
                "url": f"https://huggingface.co/datasets/{DATASET}"}
PARQUET = "data/train-00000-of-00001.parquet"
COLUMNS = ("id", "Position", "Highlights", "Moreinfo", "CV", "Primary Keyword", "English Level", "Experience Years")
PROMPT_VERSION = "translate-v1"
# Roles of the Djinni "Primary Keyword" field: data and AI roles weighted up, other IT roles kept so
# that "no evidence" (level 0) stays well represented.
DEFAULT_QUOTA = {"Data Science": 50, "Data Analyst": 25, "Data Engineer": 20, "Python": 25, "Lead": 10,
                 "Project Manager": 15, "Product Manager": 10, "Business Analyst": 15, "JavaScript": 20, "Java": 15,
                 ".NET": 10, "QA": 15, "QA Automation": 10, "DevOps": 10, "Design": 10, "Marketing": 10, "HR": 5,
                 "Support": 5}
# Also run by Arrow (RE2) on the parquet file: keep to syntax both engines read the same way.
AI_PATTERN = (r"\b(?:ai|a\.i\.|artificial intelligence|machine learning|ml|deep learning|neural|nlp|llms?|"
              r"gpt|chatgpt|openai|copilot|gemini|claude|prompt(?:ing)?|generative|genai|langchain|rag|"
              r"computer vision|pytorch|tensorflow|keras|scikit-learn|sklearn|hugging ?face|transformers?|"
              r"midjourney|stable diffusion|chatbots?)\b")
AI_TERMS = re.compile(AI_PATTERN, re.I)
_PLACEHOLDER = re.compile(r"\[[A-Z_]+\]")
_VIETNAMESE = re.compile(r"[ăâđêôơưàáạảãằắặẳẵầấậẩẫèéẹẻẽềếệểễìíịỉĩòóọỏõồốộổỗờớợởỡùúụủũừứựửữỳýỵỷỹ]", re.I)


def mentions_ai(row: dict) -> bool:
    return bool(AI_TERMS.search(" ".join(str(row.get(k) or "") for k in ("Position", "CV"))))


def download(cache: Path, revision: str, client: httpx.Client | None = None, attempts: int = 10,
             wait=time.sleep) -> Path:
    """The dataset's parquet file at a fixed revision, downloaded once into cache.

    An interrupted download resumes with an HTTP range request; the file is accepted only when its
    size and SHA-256 match the dataset repository's record of it.
    """
    path = cache / f"djinni-{revision[:12]}.parquet"
    if path.exists():
        return path
    cache.mkdir(parents=True, exist_ok=True)
    token = os.environ.get("HF_TOKEN")
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    client = client or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(60, read=120), headers=auth)
    folder = PARQUET.rsplit("/", 1)[0]
    listing = client.get(f"https://huggingface.co/api/datasets/{DATASET}/tree/{revision}/{folder}").raise_for_status()
    record = next(f for f in listing.json() if f["path"] == PARQUET)
    size, sha256 = record["lfs"]["size"], record["lfs"]["oid"]
    partial = path.with_suffix(".part")
    for attempt in range(attempts):
        done = partial.stat().st_size if partial.exists() else 0
        if done >= size:
            break
        try:
            with client.stream("GET", f"https://huggingface.co/datasets/{DATASET}/resolve/{revision}/{PARQUET}",
                               headers={"Range": f"bytes={done}-"} if done else {}) as response:
                response.raise_for_status()
                # A server that ignores the range sends the whole file again.
                with open(partial, "ab" if response.status_code == 206 else "wb") as handle:
                    for chunk in response.iter_bytes():
                        handle.write(chunk)
        except httpx.TransportError as exc:
            print(f"download interrupted at {partial.stat().st_size if partial.exists() else 0} of {size} bytes "
                  f"({type(exc).__name__}); retrying", file=sys.stderr)
            wait(min(60, 2 ** attempt))
    if not partial.exists() or partial.stat().st_size != size or file_sha256(partial) != sha256:
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"download of {PARQUET} failed or did not match its SHA-256; run sample again")
    partial.rename(path)
    return path


def candidates_from_rows(rows, roles, min_chars: int = 400, max_chars: int = 6000) -> list[dict]:
    """ID, role and AI mention of each profile of the given roles whose text length is in range."""
    return [{"id": r["id"], "Primary Keyword": r["Primary Keyword"], "_ai_mention": mentions_ai(r)} for r in rows
            if r.get("Primary Keyword") in roles and min_chars <= len(r.get("CV") or "") <= max_chars]


def candidates_from_parquet(path: Path, roles, min_chars: int = 400, max_chars: int = 6000) -> list[dict]:
    """As candidates_from_rows, computed in Arrow so that only IDs and flags reach Python."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    table = pq.read_table(path, columns=["id", "Position", "CV", "Primary Keyword"])
    length = pc.utf8_length(pc.fill_null(table["CV"], ""))
    table = table.filter(pc.and_(pc.is_in(table["Primary Keyword"], value_set=pa.array(sorted(roles))),
                                 pc.and_(pc.greater_equal(length, min_chars), pc.less_equal(length, max_chars))))
    ai = pc.or_(*(pc.fill_null(pc.match_substring_regex(table[c], AI_PATTERN, ignore_case=True), False)
                  for c in ("Position", "CV")))
    return [{"id": i, "Primary Keyword": k, "_ai_mention": a} for i, k, a in
            zip(table["id"].to_pylist(), table["Primary Keyword"].to_pylist(), ai.to_pylist())]


def rows_by_id(path: Path, ids: list[str]) -> list[dict]:
    """Full rows of the given IDs, in the given order."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    table = pq.read_table(path, columns=list(COLUMNS))
    found = {r["id"]: r for r in table.filter(pc.is_in(table["id"], value_set=pa.array(ids))).to_pylist()}
    return [found[i] for i in ids]


def _rank(seed: int, record_id: str) -> str:
    return hashlib.sha256(f"{seed}:{record_id}".encode()).hexdigest()


def sample(candidates: list[dict], quota: dict[str, int], seed: int, ai_share: float) -> tuple[list[dict], dict]:
    """Candidates meeting the quota, in seeded-hash order; returns them and what could not be met.

    A role with fewer AI-mentioning profiles than its share is topped up with other profiles of the role.
    """
    pools: dict[tuple, list[dict]] = {(k, ai): [] for k in quota for ai in (True, False)}
    for candidate in sorted(candidates, key=lambda c: _rank(seed, c["id"])):
        if candidate["Primary Keyword"] in quota:
            pools[(candidate["Primary Keyword"], bool(candidate["_ai_mention"]))].append(candidate)
    selected, shortfall = [], {}
    for keyword in sorted(quota):
        ai = pools[(keyword, True)][:min(quota[keyword], math.ceil(quota[keyword] * ai_share))]
        other = pools[(keyword, False)][:quota[keyword] - len(ai)]
        selected += ai + other
        if len(ai) + len(other) < quota[keyword]:
            shortfall[keyword] = quota[keyword] - len(ai) - len(other)
    return selected, shortfall


def source_text(row: dict) -> str:
    """The profile as a CV: role line, highlights and the free-text description, with headings."""
    parts = [str(row.get("Position") or "").strip()]
    if (row.get("Highlights") or "").strip():
        parts += ["", "ACHIEVEMENTS", row["Highlights"].strip()]
    if (row.get("Moreinfo") or "").strip():
        parts += ["", "ABOUT ME", row["Moreinfo"].strip()]
    elif (row.get("CV") or "").strip():
        parts += ["", "ABOUT ME", row["CV"].strip()]
    return "\n".join(parts).strip()


def keep_english(record_id: str, seed: int, english_share: float) -> bool:
    digest = hashlib.sha256(f"{seed}:lang:{record_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2 ** 64 < english_share


def messages(text: str) -> list[dict]:
    system = ("You translate IT candidates' CVs from English into Vietnamese, as a Vietnamese IT professional would "
              "write their own CV. The translation is used to build a labelled dataset, so it must be faithful.")
    user = ("Translate the CV below into Vietnamese.\n"
            "- Keep every fact, claim, number, date and list item; do not add, drop, soften or strengthen anything.\n"
            "- Keep names of technologies, libraries, products, companies, certificates and common English job titles "
            "(e.g. Data Scientist, Tech Lead) in English, as Vietnamese IT CVs usually do.\n"
            "- Translate the headings ACHIEVEMENTS and ABOUT ME as THÀNH TÍCH and GIỚI THIỆU BẢN THÂN.\n"
            "- Keep the line breaks and list markers, and keep placeholders such as [EMAIL] or [NAME] exactly.\n"
            "Return only JSON: {\"text\": \"...\"}.\n\nCV:\n" + text)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def check_translation(original: str, translated: str) -> list[str]:
    issues = []
    if Counter(_PLACEHOLDER.findall(original)) != Counter(_PLACEHOLDER.findall(translated)):
        issues.append("placeholders_changed")
    ratio = len(translated) / max(1, len(original))
    if not 0.6 <= ratio <= 2.5:
        issues.append("length_ratio")
    letters = sum(c.isalpha() for c in translated)
    if not letters or len(_VIETNAMESE.findall(translated)) / letters < 0.05:
        issues.append("not_vietnamese")
    if residual_identifiers(translated):
        issues.append("identifier_in_translation")
    return issues


def translate(text: str, profile: AnnotatorProfile, complete_fn=complete) -> tuple[str, dict]:
    reply, usage = complete_fn(profile, messages(text))
    data = json.loads(reply.strip().removeprefix("```json").removesuffix("```"))
    translated = data.get("text") if isinstance(data, dict) else None
    if not isinstance(translated, str) or not translated.strip():
        raise ValueError("no_text")
    issues = check_translation(text, translated.strip())
    if issues:
        raise ValueError(",".join(issues))
    return translated.strip(), {k: v for k, v in usage.items() if isinstance(v, int)}


def render(text: str) -> bytes:
    from docx import Document
    document = Document()
    document.core_properties.author = ""
    for index, line in enumerate(text.splitlines()):
        paragraph = document.add_paragraph(line)
        if paragraph.runs and (index == 0 or (line.isupper() and len(line) < 40)):
            paragraph.runs[0].bold = True
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def prepare(row: dict, seed: int, english_share: float, profile: AnnotatorProfile | None, revision: str | None,
            complete_fn=complete) -> tuple[bytes, dict]:
    """One DOCX and its provenance; raises ValueError when the profile is skipped."""
    deidentified = preprocess_text(source_text(row)).text
    if residual_identifiers(deidentified):
        raise ValueError("identifier_after_deidentification")
    english = keep_english(row["id"], seed, english_share)
    translator, usage = None, {}
    text = deidentified
    if not english:
        if profile is None:
            raise ValueError("no_translator")
        text, usage = translate(deidentified, profile, complete_fn)
        translator = {"model": profile.model, "endpoint_host": profile.public()["endpoint_host"],
                      "prompt_version": PROMPT_VERSION, "temperature": profile.temperature}
    provenance = {**DATASET_INFO, "dataset_revision": revision, "record_id": row["id"], "origin": f"djinni:{row['id']}",
                  "primary_keyword": row.get("Primary Keyword"), "experience_years": row.get("Experience Years"),
                  "english_level": row.get("English Level"), "language": "en" if english else "vi",
                  "translated": not english, "translator": translator, "usage": usage,
                  "source_sha256": hashlib.sha256(deidentified.encode()).hexdigest(),
                  "sampling": {"seed": seed, "ai_mention": bool(row.get("_ai_mention"))}}
    return render(text), provenance


def translate_all(out: Path, rows: list[dict], seed: int, english_share: float, profile: AnnotatorProfile | None,
                  revision: str | None, limit: int | None = None, upload_fn=None, complete_fn=complete) -> Counter:
    """Prepare up to `limit` profiles not yet in out/provenance.jsonl, and count what happened.

    upload_fn(name, content, provenance) imports one DOCX and returns its document ID. It first imports
    earlier records that were never imported (a --limit spot-check without --upload) from their saved
    DOCX, so the profiles read during a spot-check are not left out of the dataset.
    """
    log_path = out / "provenance.jsonl"
    records = _read_log(log_path)
    outcome = Counter()
    with open(log_path, "a", encoding="utf-8") as log:
        def keep(record):
            records[record["record_id"]] = record
            log.write(json.dumps(record, ensure_ascii=False) + "\n")
            log.flush()

        for record in [r for r in records.values() if upload_fn and not r.get("document_id")]:
            provenance = {k: v for k, v in record.items() if k not in ("file", "document_id")}
            keep({**record, "document_id": upload_fn(record["file"], (out / record["file"]).read_bytes(), provenance)})
            outcome["imported_earlier"] += 1
        for row in _by_role_in_turn([r for r in rows if r["id"] not in records]):
            if limit is not None and outcome["prepared"] >= limit:
                break
            try:
                content, provenance = prepare(row, seed, english_share, profile, revision, complete_fn)
            except (LlmUnavailable, ValueError, KeyError) as exc:  # ValueError covers a malformed JSON reply
                outcome[f"skipped: {exc or type(exc).__name__}"] += 1
                continue
            name = f"djinni-{row['id']}-{provenance['language']}.docx"
            (out / name).write_bytes(content)
            document_id = upload_fn(name, content, provenance) if upload_fn else None
            keep({"file": name, **provenance, **({"document_id": document_id} if document_id else {})})
            outcome["prepared"] += 1
            print(f"{name}: {provenance['primary_keyword']}", flush=True)
    outcome["remaining"] = sum(row["id"] not in records for row in rows)
    return outcome


def _by_role_in_turn(rows: list[dict]) -> list[dict]:
    """One profile per role in turn, so a limited or stopped run covers every role."""
    by_role: dict = {}
    for row in rows:
        by_role.setdefault(row.get("Primary Keyword"), []).append(row)
    return [row for turn in itertools.zip_longest(*by_role.values()) for row in turn if row is not None]


def _read_log(path: Path) -> dict[str, dict]:
    """Records by profile ID; a later line (the import of a spot-checked profile) replaces an earlier one."""
    if not path.exists():
        return {}
    records = (json.loads(line) for line in open(path, encoding="utf-8") if line.strip())
    return {record["record_id"]: record for record in records}


def translator_from_env(env=None) -> AnnotatorProfile | None:
    env = os.environ if env is None else env

    def get(key, default=None):
        return env.get(f"CV_TRANSLATE_{key}") or env.get(f"CV_LLM_{key}") or default
    if not get("MODEL"):
        return None
    return AnnotatorProfile(name="translate", base_url=get("BASE_URL", "https://api.openai.com/v1").rstrip("/"),
                            model=get("MODEL"), api_key=get("API_KEY", ""), prompt_version=PROMPT_VERSION,
                            temperature=float(get("TEMPERATURE", "0.2")), seed=None)


def _quota(value: str | None) -> dict[str, int]:
    if not value:
        return DEFAULT_QUOTA
    pairs = (item.rsplit("=", 1) for item in value.split(",") if item.strip())
    return {k.strip(): int(v) for k, v in pairs}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    s = commands.add_parser("sample")
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--seed", type=int, default=13)
    s.add_argument("--quota", help='role=count pairs, e.g. "Data Science=60,QA=10"; default: DEFAULT_QUOTA')
    s.add_argument("--ai-share", type=float, default=0.5)
    s.add_argument("--min-chars", type=int, default=400, help="shortest profile text to draw")
    s.add_argument("--exclude", type=Path, action="append", default=[],
                   help="sample.jsonl of an earlier sample; its profiles are not drawn again")
    s.add_argument("--parquet", type=Path, help=f"a local copy of {PARQUET} at the current revision, instead of downloading")
    t = commands.add_parser("translate")
    t.add_argument("--out", type=Path, required=True)
    t.add_argument("--english-share", type=float, default=0.3)
    t.add_argument("--limit", type=int, help="prepare at most this many new profiles, e.g. to read a few first")
    t.add_argument("--upload", help="API base URL; imports each CV as source B")
    t.add_argument("--token", help="admin access token for --upload")
    args = parser.parse_args()

    if args.command == "sample":
        revision = httpx.get(f"https://huggingface.co/api/datasets/{DATASET}", timeout=60).raise_for_status().json()["sha"]
        path = args.parquet or download(args.out / "cache", revision)
        quota = _quota(args.quota)
        drawn = {json.loads(line)["id"] for earlier in args.exclude for line in open(earlier, encoding="utf-8")
                 if line.strip()}
        candidates = [c for c in candidates_from_parquet(path, quota, min_chars=args.min_chars) if c["id"] not in drawn]
        chosen, shortfall = sample(candidates, quota, args.seed, args.ai_share)
        flags = {c["id"]: c["_ai_mention"] for c in chosen}
        rows = [dict(row, _ai_mention=flags[row["id"]]) for row in rows_by_id(path, [c["id"] for c in chosen])]
        meta = {**DATASET_INFO, "dataset_revision": revision, "parquet_sha256": file_sha256(path), "seed": args.seed,
                "ai_share": args.ai_share, "min_chars": args.min_chars,
                "excluded": len(drawn), "quota": quota, "selected": len(rows), "shortfall": shortfall}
        (args.out / "sample.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        with open(args.out / "sample.jsonl", "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(json.dumps({"selected": len(rows), "by_role": Counter(r["Primary Keyword"] for r in rows),
                          "ai_mention": sum(r["_ai_mention"] for r in rows), "shortfall": shortfall},
                         ensure_ascii=False, indent=2))
        return

    meta = json.loads((args.out / "sample.json").read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in open(args.out / "sample.jsonl", encoding="utf-8") if line.strip()]
    profile = translator_from_env()
    if profile is None and args.english_share < 1:
        sys.exit("Set CV_TRANSLATE_MODEL or CV_LLM_MODEL (and BASE_URL / API_KEY) for the translator.")
    upload_fn = None
    if args.upload:
        if not (args.token or "").strip():
            sys.exit("--upload needs --token: an admin access token from /connect/token (it is empty).")

        def upload_fn(name, content, provenance):
            return upload(args.upload, args.token.strip(), name, content, provenance, source="B")
    try:
        outcome = translate_all(args.out, rows, meta["seed"], args.english_share, profile,
                                meta.get("dataset_revision"), limit=args.limit, upload_fn=upload_fn)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403):
            sys.exit(f"The API refused the import ({exc.response.status_code}): the token is wrong or has expired. "
                     "Get a new one and run the same command again; finished profiles are kept.")
        raise
    print(json.dumps(dict(outcome), ensure_ascii=False))
    if outcome["remaining"]:
        print(f"{outcome['remaining']} profiles left: run the same command again (with --upload to import) to continue.")


if __name__ == "__main__":
    main()
