"""Silver CVs with evidence spans, most of them translated into Vietnamese, for Branch E (docs/branch-e-silver-protocol.md).

The evidence comes from the recorded replies of the silver labeller (silver.py), which quote it. The translator returns
the Vietnamese CV and the Vietnamese wording of each quote; a CV is left out when a translation check fails or a quote is
not found in the translated text. Only de-identified text is sent. Replies are cached, so a stopped run continues
without paying again. Everything is written under data/cv-private/.

trial  Translates the first CVs with evidence and writes worksheet.html, where a person compares them with the originals.
score  Reads the exported review and records whether the trial passed.
run    Translates all selected CVs and writes silver-vi.jsonl with these and the CVs kept in English. It needs a passed trial.

Usage: CV_SILVER_API_KEY=... python -m cv_analyzer.research.silver_translate {trial,score,run} CONFIG.yaml [REVIEW.json]
"""
import argparse
import html
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from ..annotation import align
from ..annotation.framework import from_seed
from ..annotation.llm import AnnotatorProfile, LlmUnavailable
from ..preprocessing import preprocess_text
from ..preprocessing.normalize import normalize_text
from . import baselines, silver, tier3
from .dataset import GROUP_NAMES_VI, file_sha256
from .public_resumes import TRANSLATION_RULES, TRANSLATOR, check_translation, keep_english

PROMPT_VERSION = "translate-spans-v1"
VERDICTS = {
    "accept": "Đạt: đúng nghĩa và bằng chứng được tô đúng chỗ",
    "meaning": "Sai nghĩa: thêm, thiếu hoặc đổi nội dung",
    "evidence": "Sai chỗ: phần tô vàng không ứng với bản gốc",
}


def _recorded_only(profile, conversation):
    raise LlmUnavailable("not recorded")


def with_evidence(documents: list[dict], label_config: dict) -> list[dict]:
    """The silver documents with the evidence spans of the recorded replies, per group above level 0."""
    framework = from_seed(baselines._path(label_config["framework"]))
    client = tier3.CachedClient(silver.profile(label_config), baselines._path(label_config["cache"]), _recorded_only,
                                sleep=lambda seconds: None)
    result = []
    for document in documents:
        groups = tier3.label(client, framework, document, [], 0)["groups"]
        if {g: v["level"] for g, v in groups.items()} != document["levels"]:
            raise ValueError(f"the recorded reply for {document['id']} has other levels")
        result.append({**document, "evidence": {g: v["evidence"] for g, v in groups.items() if v["level"] and v["evidence"]}})
    return result


def positions(document: dict) -> list[tuple[int, int]]:
    return sorted({(e["start"], e["end"]) for spans in document["evidence"].values() for e in spans})


def messages(document: dict) -> list[dict]:
    quotes = [document["text"][start:end] for start, end in positions(document)]
    user = (TRANSLATION_RULES
            + "\nBelow the CV is a numbered list of passages from it. For each one, copy from your translation the words that "
              "translate exactly this passage: one continuous part of the translated text, character for character, without "
              "\"...\". Keep the order; the list may be empty.\n"
              "Return only JSON: {\"text\": \"<the whole translated CV>\", \"passages\": [\"<passage 1>\", ...]}.\n\nCV:\n<cv>\n"
            + document["text"] + "\n</cv>\n\nPassages:\n" + json.dumps(dict(enumerate(quotes, 1)), ensure_ascii=False, indent=1))
    return [{"role": "system", "content": TRANSLATOR}, {"role": "user", "content": user}]


def read_reply(reply: str, document: dict) -> tuple[dict | None, list[str]]:
    """The translated document, or what is wrong with the reply."""
    try:
        data = json.loads(reply.strip().removeprefix("```json").removesuffix("```"))
        text, passages = data["text"].strip(), data["passages"]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, ["no JSON object with text and passages"]
    issues = check_translation(document["text"], text)
    wanted = positions(document)
    if not isinstance(passages, list) or len(passages) != len(wanted) or not all(isinstance(p, str) for p in passages):
        return None, [*issues, f"passages must be a list of {len(wanted)} strings"]
    done = preprocess_text(text)
    located = [align.locate(done.text, normalize_text(p)) for p in passages]
    issues += [f"passage {n} is not in the translated text" for n, span in enumerate(located, 1) if span is None]
    if issues:
        return None, issues
    moved = dict(zip(wanted, located))
    evidence = {g: [{**e, "start": moved[e["start"], e["end"]][0], "end": moved[e["start"], e["end"]][1]} for e in spans]
                for g, spans in document["evidence"].items()}
    return {**document, "language": "vi", "text": done.text, "sections": done.sections, "evidence": evidence}, []


def translate(client, document: dict) -> dict:
    """One translation with at most one repair."""
    conversation, cost, first = messages(document), 0.0, []
    for attempt in range(2):
        response = client(conversation, 0)
        cost += (response["usage"] or {})["cost"]
        translated, issues = read_reply(response["reply"], document)
        if translated:
            break
        first = first or issues
        conversation = [*conversation, {"role": "assistant", "content": response["reply"]},
                        {"role": "user", "content": "This reply has problems: " + "; ".join(issues)
                         + ". Return the complete corrected JSON object only."}]
    return {"id": document["id"], "document": translated, "issues": issues, "first_issues": first, "cost_usd": cost}


def translate_all(client, documents: list[dict], workers: int, max_cost: float, log=print) -> list[dict]:
    """Outcomes in order. Works in batches, so that it stops soon after max_cost is reached."""
    tier3.refuse_unsafe(documents)
    outcomes: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(documents), 5 * workers):
            outcomes += pool.map(lambda d: translate(client, d), documents[start:start + 5 * workers])
            cost = sum(o["cost_usd"] for o in outcomes)
            log(f"{len(outcomes)}/{len(documents)} translated, ${cost:.3f}", flush=True)
            if cost >= max_cost and len(outcomes) < len(documents):
                raise SystemExit(f"stopped at ${cost:.2f}, the limit is ${max_cost:.2f}")
    return outcomes


def _marked(document: dict) -> str:
    """The text with each evidence passage marked; overlapping passages are merged."""
    text, out, position = document["text"], [], 0
    merged: list[list[int]] = []
    for start, end in positions(document):
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    for start, end in merged:
        out += [html.escape(text[position:start]), "<mark>", html.escape(text[start:end]), "</mark>"]
        position = end
    return "".join(out) + html.escape(text[position:])


def _passages(original: dict, translated: dict) -> str:
    rows = []
    for group, spans in original["evidence"].items():
        for a, b in zip(spans, translated["evidence"][group]):
            rows.append(f"<tr><td>{html.escape(GROUP_NAMES_VI[group])}</td><td>{html.escape(original['text'][a['start']:a['end']])}</td>"
                        f"<td>{html.escape(translated['text'][b['start']:b['end']])}</td></tr>")
    return "".join(rows)


def worksheet(pairs: list[tuple[dict, dict]]) -> str:
    cards = []
    for n, (original, translated) in enumerate(pairs, 1):
        choices = "".join(f'<label><input type="radio" name="v{n}" value="{key}"> {text}</label>' for key, text in VERDICTS.items())
        cards.append(f"""<section data-id="{html.escape(original['id'])}">
<h2>{n}. {html.escape(original['primary_keyword'])}</h2>
<div class="pair"><div><h3>Bản gốc</h3><pre lang="en">{_marked(original)}</pre></div>
<div><h3>Bản dịch</h3><pre>{_marked(translated)}</pre></div></div>
<table><tr><th>Nhóm</th><th>Bằng chứng gốc</th><th>Bằng chứng trong bản dịch</th></tr>{_passages(original, translated)}</table>
<div class="choices">{choices}<input type="text" placeholder="Ghi chú (tùy chọn)" aria-label="Ghi chú"></div></section>""")
    return f"""<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Phiếu kiểm tra bản dịch</title><style>
body{{font:16px/1.5 system-ui,sans-serif;max-width:1300px;margin:24px auto;padding:0 16px 80px;color:#1e293b}}
section{{border-top:1px solid #cbd5e1;padding:16px 0}} h2{{font-size:1.1rem}} h3{{font-size:1rem}} mark{{background:#fef08a}}
.pair{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,380px),1fr));gap:16px}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;background:#f8fafc;padding:12px;margin:0}} label{{display:block}}
table{{border-collapse:collapse;margin:16px 0;width:100%}} td,th{{border:1px solid #cbd5e1;padding:6px;text-align:left;vertical-align:top}}
input[type=text]{{width:100%;box-sizing:border-box;margin-top:8px;padding:6px}}
footer{{position:fixed;bottom:0;left:0;right:0;background:#fff;border-top:1px solid #cbd5e1;padding:12px 16px;text-align:center}}
</style></head><body>
<h1>Phiếu kiểm tra bản dịch</h1>
<p>{len(pairs)} CV đã khử định danh. Hãy so sánh bản dịch với bản gốc: nội dung có giữ nguyên không, và phần tô vàng (bằng chứng) có ứng
với nhau không. Kết quả được lưu trong trình duyệt này; xong thì bấm “Xuất JSON”.</p>
{''.join(cards)}
<footer><span id="status"></span> <button id="export">Xuất JSON</button></footer>
<script>
const key = 'silver-translation-review';
const sections = [...document.querySelectorAll('section')];
const read = () => sections.map(s => ({{id: s.dataset.id, verdict: s.querySelector('input:checked')?.value ?? null,
  note: s.querySelector('input[type=text]').value.trim()}}));
const show = () => document.getElementById('status').textContent = `Đã xem ${{read().filter(r => r.verdict).length}}/${{sections.length}}`;
const saved = Object.fromEntries(JSON.parse(localStorage.getItem(key) ?? '[]').map(r => [r.id, r]));
for (const s of sections) {{
  const r = saved[s.dataset.id];
  if (r?.verdict) s.querySelector(`input[value="${{r.verdict}}"]`).checked = true;
  if (r?.note) s.querySelector('input[type=text]').value = r.note;
}}
document.addEventListener('input', () => {{ localStorage.setItem(key, JSON.stringify(read())); show(); }});
document.getElementById('export').addEventListener('click', () => {{
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify({{ratings: read()}}, null, 2)], {{type: 'application/json'}}));
  link.download = 'silver-translation-review.json';
  link.click();
}});
show();
</script></body></html>
"""


def score(trial: dict, review: dict, min_accepted: int) -> dict:
    ratings = review["ratings"]
    if sorted(r["id"] for r in ratings) != sorted(trial["reviewed"]):
        raise SystemExit("the review is not of this trial")
    if not all(r["verdict"] in VERDICTS for r in ratings):
        raise SystemExit("some translations have no verdict")
    counts = Counter(r["verdict"] for r in ratings)
    return {**trial, "verdicts": counts, "notes": [r for r in ratings if r["note"]], "passed": counts["accept"] >= min_accepted}


def _summary(outcomes: list[dict]) -> dict:
    failed = [o for o in outcomes if not o["document"]]
    return {"selected": len(outcomes), "translated": len(outcomes) - len(failed),
            "repaired": sum(bool(o["document"] and o["first_issues"]) for o in outcomes),
            "left_out": {o["id"]: o["issues"] for o in failed}, "cost_usd": sum(o["cost_usd"] for o in outcomes)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["trial", "score", "run"])
    parser.add_argument("config", type=Path)
    parser.add_argument("review", type=Path, nargs="?")
    args = parser.parse_args()
    config = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    out = baselines._path(config["output"])
    spec = config["translator"]
    identity = {**spec, "prompt_version": PROMPT_VERSION}
    trial_path = out / "trial.json"

    if args.command == "score":
        if not args.review:
            parser.error("score needs the exported review")
        trial = score(json.loads(trial_path.read_text(encoding="utf-8")), json.loads(args.review.read_text(encoding="utf-8")),
                      config["trial"]["min_accepted"])
        trial_path.write_text(json.dumps(trial, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"verdicts": trial["verdicts"], "passed": trial["passed"]}))
        return

    api_key = os.environ.get("CV_SILVER_API_KEY", "").strip()
    if not api_key:
        parser.error("set CV_SILVER_API_KEY")
    if args.command == "run":
        trial = json.loads(trial_path.read_text(encoding="utf-8")) if trial_path.exists() else {}
        if not trial.get("passed") or trial["translator"] != identity:
            parser.error("run trial and score first: this translator has not passed the trial")
    source = baselines._path(config["silver"]["path"])
    if file_sha256(source) != config["silver"]["sha256"]:
        parser.error(f"{source} is not the recorded file")
    label_config = yaml.safe_load(baselines._path(config["labels"]).read_text(encoding="utf-8"))
    documents = with_evidence(silver._read(source), label_config)
    selected = [d for d in documents if not keep_english(d["id"], config["seed"], config["english_share"])]
    profile = AnnotatorProfile(name="silver-translator", base_url=spec["base_url"], model=spec["model"], api_key=api_key,
                               prompt_version=PROMPT_VERSION, temperature=None, seed=None, json_mode=False,
                               max_tokens=spec["max_tokens"], extra_body=spec["extra_body"], timeout_seconds=spec["timeout_seconds"])
    client = tier3.CachedClient(profile, baselines._path(config["cache"]))

    if args.command == "trial":
        sample = [d for d in selected if d["evidence"]][:config["trial"]["documents"]]
        outcomes = translate_all(client, sample, spec["workers"], config["max_cost_usd"])
        pairs = [(d, o["document"]) for d, o in zip(sample, outcomes) if o["document"]]
        (out / "worksheet.html").write_text(worksheet(pairs), encoding="utf-8")
        report = {"translator": identity, **_summary(outcomes), "reviewed": [d["id"] for d, _ in pairs]}
        trial_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    outcomes = translate_all(client, selected, spec["workers"], config["max_cost_usd"])
    summary = _summary(outcomes)
    share = summary["translated"] / summary["selected"]
    if share < config["min_translated_share"]:
        raise SystemExit(f"only {share:.0%} of the CVs passed the checks; the protocol stops the experiment here")
    by_id = {o["id"]: o["document"] for o in outcomes}
    records = [by_id.get(d["id"], {**d, "language": "en"}) for d in documents]
    records = [r for r in records if r]
    silver._write(out / "silver-vi.jsonl", records)
    manifest = {"documents": len(records), "by_language": Counter(r["language"] for r in records),
                "with_evidence": sum(bool(r["evidence"]) for r in records), "translator": identity, **summary,
                "sha256": file_sha256(out / "silver-vi.jsonl")}
    (out / "silver-vi.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in manifest.items() if k != "left_out"}, indent=2))


if __name__ == "__main__":
    main()
