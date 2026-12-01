"""Source B: public resumes, most of them translated into Vietnamese by an LLM (thesis §2.4.1).

Real CVs (source A) cannot be collected for this thesis, so human-written public resumes take their
place in validation and test (splits.py build --eval-sources A,B). The source is the Djinni
Recruitment Dataset, English part: anonymised profiles of IT candidates posted on djinni.co in
2020-2023, MIT licence (Drushchak & Romanyshyn, UNLP 2024, https://aclanthology.org/2024.unlp-1.2).

sample     Reads random pages of the dataset through the Hugging Face datasets-server and keeps
           profiles by primary keyword (role) quota. Within a role, up to --ai-share of the profiles
           mention AI, so levels 1-3 are not too rare; the rest are drawn without looking at AI terms.
           Pages are cached, so a rerun with the same seed draws the same profiles.
translate  For each sampled profile, de-identifies the text with the analysis pipeline, then keeps it
           in English (--english-share of the profiles, chosen by seeded hash) or has an LLM translate
           it into Vietnamese without adding or dropping content. Each profile becomes one DOCX,
           optionally imported as source B with its provenance. The original and its translation are
           never both imported; the provenance "origin" keeps any later copy in the same split.

Configure the translator like the annotators: CV_TRANSLATE_BASE_URL / CV_TRANSLATE_MODEL /
CV_TRANSLATE_API_KEY, falling back to CV_LLM_*. Use a model other than the two annotators'.

Usage:
  python -m cv_analyzer.research.public_resumes sample --out DIR [--seed 13] [--quota "Data Science=60,..."]
  python -m cv_analyzer.research.public_resumes translate --out DIR [--english-share 0.3]
         [--upload http://localhost:5000 --token TOKEN]
"""
import argparse
import hashlib
import io
import json
import math
import os
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

from ..annotation.guard import residual_identifiers
from ..annotation.llm import AnnotatorProfile, LlmUnavailable, complete
from ..preprocessing import preprocess_text
from .synthetic_llm import upload

DATASET = "lang-uk/recruitment-dataset-candidate-profiles-english"
DATASET_INFO = {"dataset": DATASET, "licence": "MIT", "citation": "Drushchak & Romanyshyn (2024), UNLP @ LREC-COLING",
                "url": f"https://huggingface.co/datasets/{DATASET}"}
ROWS_URL = "https://datasets-server.huggingface.co/rows"
PAGE = 100
PROMPT_VERSION = "translate-v1"
# Roles of the Djinni "Primary Keyword" field: data and AI roles weighted up, other IT roles kept so
# that "no evidence" (level 0) stays well represented.
DEFAULT_QUOTA = {"Data Science": 50, "Data Analyst": 25, "Data Engineer": 20, "Python": 25, "Lead": 10,
                 "Project Manager": 15, "Product Manager": 10, "Business Analyst": 15, "JavaScript": 20, "Java": 15,
                 ".NET": 10, "QA": 15, "QA Automation": 10, "DevOps": 10, "Design": 10, "Marketing": 10, "HR": 5,
                 "Support": 5}
AI_TERMS = re.compile(r"\b(?:ai|a\.i\.|artificial intelligence|machine learning|ml|deep learning|neural|nlp|llms?|"
                      r"gpt|chatgpt|openai|copilot|gemini|claude|prompt(?:ing)?|generative|genai|langchain|rag|"
                      r"computer vision|pytorch|tensorflow|keras|scikit-learn|sklearn|hugging ?face|transformers?|"
                      r"midjourney|stable diffusion|chatbots?)\b", re.I)
_PLACEHOLDER = re.compile(r"\[[A-Z_]+\]")
_VIETNAMESE = re.compile(r"[ăâđêôơưàáạảãằắặẳẵầấậẩẫèéẹẻẽềếệểễìíịỉĩòóọỏõồốộổỗờớợởỡùúụủũừứựửữỳýỵỷỹ]", re.I)


def mentions_ai(row: dict) -> bool:
    return bool(AI_TERMS.search(" ".join(str(row.get(k) or "") for k in ("Position", "CV"))))


def fetch_page(offset: int, cache: Path, get=httpx.get) -> list[dict]:
    path = cache / f"rows-{offset:07d}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    for attempt in range(4):
        response = get(ROWS_URL, params={"dataset": DATASET, "config": "default", "split": "train",
                                         "offset": offset, "length": PAGE}, timeout=60)
        if response.status_code == 200:
            rows = [r["row"] for r in response.json()["rows"]]
            cache.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            return rows
        time.sleep(2 ** attempt)
    raise RuntimeError(f"datasets-server returned {response.status_code} for offset {offset}")


def sample(total_rows: int, quota: dict[str, int], seed: int, ai_share: float, fetch, min_chars: int = 400,
           max_chars: int = 6000, max_pages: int = 600) -> tuple[list[dict], dict]:
    """Profiles meeting the quota, drawn from seeded random pages; returns them and what could not be met.

    A role with fewer AI-mentioning profiles than its share is topped up with other profiles of the role.
    """
    wanted = {}
    for keyword, count in quota.items():
        ai = math.ceil(count * ai_share)
        wanted[(keyword, True)], wanted[(keyword, False)] = ai, count - ai
    chosen: dict[tuple, list[dict]] = {key: [] for key in wanted}
    spare: dict[str, list[dict]] = {keyword: [] for keyword in quota}
    seen = set()
    offsets = list(range(0, total_rows, PAGE))
    random.Random(seed).shuffle(offsets)
    for offset in offsets[:max_pages]:
        for row in fetch(offset):
            keyword = row.get("Primary Keyword")
            text = row.get("CV") or ""
            if keyword not in quota or row["id"] in seen or not min_chars <= len(text) <= max_chars:
                continue
            key = (keyword, mentions_ai(row))
            if len(chosen[key]) < wanted[key]:
                chosen[key].append(row)
            elif not key[1] and len(spare[keyword]) < wanted[(keyword, True)]:
                spare[keyword].append(row)
            else:
                continue
            seen.add(row["id"])
        if all(len(chosen[k]) >= wanted[k] for k in wanted):
            break
    rows, shortfall = [], {}
    for keyword in sorted(quota):
        ai = chosen[(keyword, True)]
        other = chosen[(keyword, False)] + spare[keyword][:wanted[(keyword, True)] - len(ai)]
        rows += [dict(row, _ai_mention=True) for row in ai] + [dict(row, _ai_mention=False) for row in other]
        if len(ai) + len(other) < quota[keyword]:
            shortfall[keyword] = quota[keyword] - len(ai) - len(other)
    return rows, shortfall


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
    s.add_argument("--max-pages", type=int, default=600)
    t = commands.add_parser("translate")
    t.add_argument("--out", type=Path, required=True)
    t.add_argument("--english-share", type=float, default=0.3)
    t.add_argument("--upload", help="API base URL; imports each CV as source B")
    t.add_argument("--token", help="admin access token for --upload")
    args = parser.parse_args()

    if args.command == "sample":
        info = httpx.get(f"https://huggingface.co/api/datasets/{DATASET}", timeout=60).json()
        total = info["cardData"]["dataset_info"]["splits"][0]["num_examples"]
        rows, shortfall = sample(total, _quota(args.quota), args.seed, args.ai_share,
                                 lambda offset: fetch_page(offset, args.out / "cache"), max_pages=args.max_pages)
        args.out.mkdir(parents=True, exist_ok=True)
        meta = {**DATASET_INFO, "dataset_revision": info.get("sha"), "seed": args.seed, "ai_share": args.ai_share,
                "quota": _quota(args.quota), "selected": len(rows), "shortfall": shortfall}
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
    log_path = args.out / "provenance.jsonl"
    done = {json.loads(line)["record_id"] for line in open(log_path, encoding="utf-8")} if log_path.exists() else set()
    skipped = Counter()
    with open(log_path, "a", encoding="utf-8") as log:
        for row in rows:
            if row["id"] in done:
                continue
            try:
                content, provenance = prepare(row, meta["seed"], args.english_share, profile, meta.get("dataset_revision"))
            except (LlmUnavailable, ValueError, KeyError, json.JSONDecodeError) as exc:
                skipped[str(exc) or type(exc).__name__] += 1
                continue
            name = f"djinni-{row['id']}-{provenance['language']}.docx"
            (args.out / name).write_bytes(content)
            record = {"file": name, **provenance}
            if args.upload:
                record["document_id"] = upload(args.upload, args.token or "", name, content, provenance, source="B")
            log.write(json.dumps(record, ensure_ascii=False) + "\n")
            print(f"{name}: {provenance['primary_keyword']}")
    if skipped:
        print(f"skipped: {dict(skipped)}")


if __name__ == "__main__":
    main()
