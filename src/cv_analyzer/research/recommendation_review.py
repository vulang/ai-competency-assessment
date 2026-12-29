"""Worksheet for the expert rating of the recommendations a CV profile gives (thesis §2.14, §3.10).

The recommendations of a group are the behavior indicators the CV should show next. They are produced by the serving
code (serving/inference.py) with the approved bundle; for a bundle with an LLM the replies are the recorded Phase 6
ones, so nothing is sent and nothing is trained. The levels are those the bundle gives. The sample has the same number of CVs per group, half with evidence (level 1-3) and half
without where there are enough, and no CV appears twice.

The worksheet contains de-identified CV text, so it stays in data/cv-private.

Usage: python -m cv_analyzer.research.recommendation_review build BUNDLE_DIR SENSITIVITY_CONFIG.yaml --out DIR
       python -m cv_analyzer.research.recommendation_review score DIR recommendation-review.json
"""
import argparse
import html
import json
import os
from pathlib import Path

import numpy as np
import yaml

from ..annotation.llm import LlmUnavailable
from ..bundle import sha256_file
from ..serving import bundles, inference
from . import baselines, sensitivity
from .branch_e import wilson_interval
from .dataset import GROUP_NAMES_VI, GROUPS, LEVEL_NAMES
from .eval.data import load_dev

VERDICTS = {
    "accept": "Hợp lý: đúng nhóm, CV chưa thể hiện, và ứng viên có thể làm theo",
    "partial": "Một phần: có mục hợp lý, có mục thừa, đã có trong CV hoặc quá chung",
    "reject": "Không hợp lý: sai nhóm, đã có trong CV, hoặc không giúp ích",
}


def choose(levels: dict[str, dict[str, int]], per_group: int, seed: int) -> list[tuple[str, str]]:
    """(CV, group) pairs in random order: per group, half at level 1-3 and the rest at level 0, each CV once."""
    rng = np.random.default_rng(seed)
    used, chosen = set(), []
    for group in GROUPS:
        ids = [sorted(levels)[i] for i in rng.permutation(len(levels))]
        with_evidence = [i for i in ids if 1 <= levels[i][group] <= 2 and i not in used][:per_group // 2]
        without = [i for i in ids if levels[i][group] == 0 and i not in used][:per_group - len(with_evidence)]
        used.update(with_evidence + without)
        chosen += [(i, group) for i in with_evidence + without]
    return [chosen[i] for i in rng.permutation(len(chosen))]


def replay(client) -> callable:
    """An LLM call that only answers from the recorded replies."""
    def complete(profile, conversation):
        path = client.cache_dir / f"{client.key(conversation, 0)}.json"
        if not path.exists():
            raise LlmUnavailable("not recorded")
        entry = json.loads(path.read_text(encoding="utf-8"))
        return entry["reply"], entry["usage"]
    return complete


def profiles(records: list[dict], loaded, complete) -> dict[str, dict[str, dict]]:
    """The served result of every group per CV; every CV must be answered by the primary tier of the bundle."""
    found = {}
    for record in records:
        profile = inference.analyse(record, loaded, complete_fn=complete)
        if profile["fallback"]:
            raise SystemExit(f"{record['id']} was answered by {profile['tier_used']}: {profile['attempts']}")
        found[record["id"]] = {g["group"]: g for g in profile["groups"]}
    return found


def build_items(records: dict[str, dict], pairs: list[tuple[str, str]], served: dict[str, dict[str, dict]], framework: dict) -> list[dict]:
    names = {i["code"]: i["text_vi"] for g in framework["groups"] for i in g["indicators"]}
    items = []
    for cv, group in pairs:
        cell = served[cv][group]
        items.append({"item_id": f"{cv}:{group}", "group": group, "predicted_level": cell["level"], "status": cell["status"],
                      "evidence": [[e["start"], e["end"]] for e in cell["evidence"]],
                      "recommended": [{"code": c, "text": names[c]} for c in cell["missing_indicators"]],
                      "text": records[cv]["text"]})
    return items


def _marked(text: str, spans: list[list[int]]) -> str:
    out, position = [], 0
    for start, end in spans:
        if start >= position:
            out += [html.escape(text[position:start]), "<mark>", html.escape(text[start:end]), "</mark>"]
            position = end
    return "".join(out) + html.escape(text[position:])


def worksheet(items: list[dict], bundle: str) -> str:
    cards = []
    for n, item in enumerate(items, 1):
        level = "cần xem xét" if item["status"] == "NEEDS_REVIEW" else LEVEL_NAMES[item["predicted_level"]]
        choices = "".join(f'<label><input type="radio" name="v{n}" value="{key}"> {text}</label>' for key, text in VERDICTS.items())
        cards.append(f"""<section data-id="{html.escape(item['item_id'])}" data-group="{item['group']}" data-level="{item['predicted_level']}">
<h2>{n}. {html.escape(GROUP_NAMES_VI[item['group']])} — {html.escape(level)}</h2>
<p>Hệ thống gợi ý bổ sung bằng chứng cho:</p>
<ul>{''.join(f"<li>{html.escape(r['text'])}</li>" for r in item['recommended'])}</ul>
<details><summary>CV đã khử định danh (bằng chứng của nhóm được tô vàng)</summary><pre>{_marked(item['text'], item['evidence'])}</pre></details>
<div class="choices">{choices}<input type="text" placeholder="Ghi chú (tùy chọn)" aria-label="Ghi chú"></div></section>""")
    return f"""<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8"><title>Phiếu chấm khuyến nghị</title><style>
body{{font:16px/1.5 system-ui,sans-serif;max-width:900px;margin:24px auto;padding:0 16px 80px;color:#1e293b}}
section{{border-top:1px solid #cbd5e1;padding:16px 0}} h2{{font-size:1.1rem}} mark{{background:#fef08a}}
pre{{white-space:pre-wrap;font:inherit;background:#f8fafc;padding:12px}} label{{display:block}}
input[type=text]{{width:100%;box-sizing:border-box;margin-top:8px;padding:6px}}
footer{{position:fixed;bottom:0;left:0;right:0;background:#fff;border-top:1px solid #cbd5e1;padding:12px 16px;text-align:center}}
</style></head><body>
<h1>Phiếu chấm khuyến nghị ({html.escape(bundle)})</h1>
<p>{len(items)} khuyến nghị, mỗi khuyến nghị cho một nhóm năng lực của một CV. Hãy đọc CV, rồi chọn mức hợp lý của
<strong>cả danh sách gợi ý</strong>. Kết quả được lưu trong trình duyệt này; chấm xong thì bấm “Xuất JSON”.</p>
{''.join(cards)}
<footer><span id="status"></span> <button id="export">Xuất JSON</button></footer>
<script>
const key = 'recommendation-review:{html.escape(bundle)}';
const sections = [...document.querySelectorAll('section')];
const read = () => sections.map(s => ({{item_id: s.dataset.id, group: s.dataset.group, predicted_level: +s.dataset.level,
  verdict: s.querySelector('input:checked')?.value ?? null, note: s.querySelector('input[type=text]').value.trim()}}));
const show = () => document.getElementById('status').textContent = `Đã chấm ${{read().filter(r => r.verdict).length}}/${{sections.length}}`;
const saved = Object.fromEntries(JSON.parse(localStorage.getItem(key) ?? '[]').map(r => [r.item_id, r]));
for (const s of sections) {{
  const r = saved[s.dataset.id];
  if (r?.verdict) s.querySelector(`input[value="${{r.verdict}}"]`).checked = true;
  if (r?.note) s.querySelector('input[type=text]').value = r.note;
}}
document.addEventListener('input', () => {{ localStorage.setItem(key, JSON.stringify(read())); show(); }});
document.getElementById('export').addEventListener('click', () => {{
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify({{ratings: read()}}, null, 2)], {{type: 'application/json'}}));
  link.download = 'recommendation-review.json';
  link.click();
}});
show();
</script></body></html>
"""


def rates(ratings: list[dict]) -> dict:
    counts = {name: sum(r["verdict"] == name for r in ratings) for name in VERDICTS}
    rated = sum(counts.values())
    return {"rated": rated, **counts, "accept_rate": counts["accept"] / rated if rated else None,
            "ci95": wilson_interval(counts["accept"], rated) if rated else None}


def render(stats: dict) -> str:
    lines = ["| Phạm vi | Số mục | Hợp lý | Một phần | Không hợp lý | Tỷ lệ hợp lý (CI 95%) |", "|---|---|---|---|---|---|"]
    for label, key in (("Tất cả", "all"), ("Nhóm có bằng chứng (mức 1–2)", "with_evidence"), ("Nhóm mức 0", "without_evidence")):
        s = stats[key]
        rate = "—" if not s["rated"] else f"{s['accept_rate']:.1%} ({s['ci95'][0]:.1%}–{s['ci95'][1]:.1%})"
        lines.append(f"| {label} | {s['rated']} | {s['accept']} | {s['partial']} | {s['reject']} | {rate} |")
    return "\n".join(lines) + "\n"


def score(directory: Path, review: Path) -> dict:
    """Acceptance over all rated items and by whether the group had evidence; the ratings must be of this worksheet."""
    items = {i["item_id"] for i in json.loads((directory / "items.json").read_text(encoding="utf-8"))["items"]}
    ratings = json.loads(review.read_text(encoding="utf-8"))["ratings"]
    if {r["item_id"] for r in ratings} != items:
        raise SystemExit("the ratings are not of this worksheet")
    parts = {"all": ratings, "with_evidence": [r for r in ratings if r["predicted_level"]],
             "without_evidence": [r for r in ratings if not r["predicted_level"]]}
    return {name: rates(part) for name, part in parts.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("bundle", type=Path)
    build.add_argument("config", type=Path)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--per-group", type=int, default=6)
    build.add_argument("--seed", type=int, default=2026)
    scoring = commands.add_parser("score")
    scoring.add_argument("directory", type=Path)
    scoring.add_argument("review", type=Path)
    args = parser.parse_args()
    if args.command == "score":
        stats = score(args.directory, args.review)
        (args.directory / "results.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
        table = render(stats)
        (args.directory / "table.md").write_text(table, encoding="utf-8")
        print(table)
        return
    config = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    os.environ["CV_TIER3_API_KEY"] = "replay"  # the service only runs Tier 3 with a key; replay() never sends it
    manifest = args.bundle / bundles.MANIFEST
    version = json.loads(manifest.read_text(encoding="utf-8"))["bundle_version"]
    loaded = bundles._load(args.bundle, version, sha256_file(manifest))
    client = sensitivity._tier3_client(config, "replay")[0]
    served = profiles(dev.records, loaded, replay(client))
    pairs = choose({cv: {g: cell["level"] for g, cell in groups.items()} for cv, groups in served.items()}, args.per_group, args.seed)
    items = build_items({r["id"]: r for r in dev.records}, pairs, served, loaded.framework)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "items.json").write_text(json.dumps({"bundle": version, "seed": args.seed, "items": items}, ensure_ascii=False,
                                                    indent=2), encoding="utf-8")
    (args.out / "worksheet.html").write_text(worksheet(items, version), encoding="utf-8")
    print(f"{len(items)} recommendations written to {args.out / 'worksheet.html'}")


if __name__ == "__main__":
    main()
