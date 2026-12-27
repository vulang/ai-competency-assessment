"""Rebuild the result tables of thesis Chapter 3 and Appendix I from the recorded runs (`make thesis-tables`).

Nothing is trained and no model is called. For each development run the metrics are computed again from its
predictions.jsonl and the labels of the locked manifest, and must equal those in its results.json; each table is
rendered again and must equal the file the run wrote. A difference stops the build, so a table in the thesis can be
traced to one run. The locked test set is not read: Table 3.8 comes from the results its single evaluation stored.

The output directory holds one Markdown file per table and index.md, which names the source run and commit of each
table and lists the tables that have no data yet. Tables hold no CV text.

Usage: python -m cv_analyzer.research.thesis_tables CONFIG.yaml [--out DIR]
"""
import argparse
import json
from pathlib import Path

import numpy as np
import yaml

from . import baselines, branch_e, compare, ensemble, fairness, iaa, recommendation_review, sensitivity, tier2, tier3
from .dataset import GROUP_NAMES_VI, GROUPS, LEVEL_NAMES
from .eval import metrics
from .eval.data import DevSet, load_dev


class TableMismatch(Exception):
    pass


def verify_metrics(dev: DevSet, run: dict) -> int:
    """Compute every model's metrics again from the predictions; returns how many models were checked."""
    result = run["result"]
    if result["manifest_sha256"] != dev.manifest_sha256:
        raise TableMismatch(f"{run['dir'].name} evaluated another manifest")
    learnable = tuple(run["config"]["evaluation"]["learnable_groups"])
    for name in run["predictions"]:
        stats = metrics.repeated(dev.labels, list(compare.arrays(run, name, dev.ids)[0]), learnable)
        for metric, value in stats.items():
            stored = result["models"][name]["metrics"][metric]
            for part in ("mean", "sd"):
                if not np.isclose(value[part], stored[part], rtol=0, atol=1e-9, equal_nan=True):
                    raise TableMismatch(f"{run['dir'].name}: {name} {metric} {part} is {value[part]}, stored {stored[part]}")
    return len(run["predictions"])


def same(rendered: str, stored: Path) -> str:
    if rendered != stored.read_text(encoding="utf-8"):
        raise TableMismatch(f"{stored} differs from the table rendered now")
    return rendered


def appendix_i(models: list[tuple[str, dict]], documents: str) -> str:
    """Per group: macro-F1, QWK, MAE and F1 per level of each model, with the confusion matrix (gold rows)."""
    fmt = baselines._fmt
    lines = [f"{documents}. Ma trận nhầm lẫn: hàng là nhãn chuẩn 0–3, cột là dự đoán 0–3, cộng trên các lần lặp."]
    for group in GROUPS:
        lines += ["", f"### {GROUP_NAMES_VI[group]} ({group})", "",
                  "| Mô hình | Macro-F1 | QWK | MAE | " + " | ".join(f"F1 {name}" for name in LEVEL_NAMES) + " | Ma trận nhầm lẫn |",
                  "|---|---|---|---|" + "---|" * len(LEVEL_NAMES) + "---|"]
        for label, model in models:
            entry = model["by_group"][group]
            confusion = "; ".join(" ".join(str(n) for n in row) for row in entry["confusion"])
            lines.append(f"| {label} | {fmt(entry['macro_f1'])} | {fmt(entry['qwk'])} | {fmt(entry['mae'])} | "
                         + " | ".join(fmt(v) for v in entry["f1_by_level"]) + f" | {confusion} |")
    lines += ["", "- “—”: không xác định, vì mức không xuất hiện trong cả nhãn và dự đoán, hoặc nhãn và dự đoán cùng một hằng số."]
    return "\n".join(lines) + "\n"


def build(dev: DevSet, config: dict) -> tuple[dict[str, str], list[dict]]:
    """Table texts by file name, and one index row per table."""
    paths = {key: baselines._path(path) for key, path in config["runs"].items() if path}
    tables, index = {}, []

    def add(file: str, title: str, text: str, run: str, commit: str | None, check: str) -> None:
        tables[file] = f"# {title}\n\n{text}"
        index.append({"file": file, "title": title, "run": run, "commit": (commit or "")[:7], "check": check})

    path = baselines._path(config["agreement"])
    stored = json.loads((path / "iaa.json").read_text(encoding="utf-8"))
    add("table-3-2.md", "Bảng 3.2", same(iaa.table_3_2(stored), path / "table-3-2.md"), "reports/iaa", None, "rendered")

    renderers = {
        "tier0-1": ("3-4", lambda run: baselines.table_3_4(run["result"], dev, run["config"])),
        "tier2": ("3-5", lambda run: tier2.table_3_5(run["result"], run["config"])),
        "tier3": ("3-6", lambda run: tier3.table_3_6(run["result"], run["config"], run["result"]["documents"])),
        "branch_e": ("3-7", lambda run: branch_e.table_3_7(run["result"], run["result"]["primary_variant"])),
        "ensemble": ("3-8", lambda run: ensemble.table_3_8(run["result"], run["config"]["table_3_8"])),
    }
    runs = {}
    for key, (number, render) in renderers.items():
        run = runs[key] = compare.load_run(paths[key])
        checked = verify_metrics(dev, run)
        name = "table-3-8-development" if key == "ensemble" else f"table-{number}"
        title = f"Bảng {number.replace('-', '.')}" + (" (tập phát triển)" if key == "ensemble" else "")
        add(f"{name}.md", title, same(render(run), paths[key] / f"table-{number}.md"), paths[key].name,
            run["environment"].get("git_commit"), f"{checked} models recomputed, table rendered")

    test = json.loads((paths["test"] / "results-test.json").read_text(encoding="utf-8"))
    add("table-3-8.md", "Bảng 3.8", (paths["test"] / "table-3-8-test.md").read_text(encoding="utf-8"), paths["test"].name, None,
        "copied from the single evaluation of the test set")

    chosen = [(m["label"], runs[m["run"]]["result"]["models"][m["model"]]) for m in config["appendix_i"]]
    add("appendix-i-development.md", "Phụ lục I.1. Kết quả theo nhóm trên tập phát triển",
        appendix_i(chosen, f"{dev.version}: {len(dev.records)} CV phát triển, dự đoán ngoài fold"),
        ", ".join(dict.fromkeys(paths[m["run"]].name for m in config["appendix_i"])), None, "rendered")
    chosen = [(m["label"], test["models"][m["name"]]) for m in config["appendix_i"]]
    add("appendix-i-test.md", "Phụ lục I.2. Kết quả theo nhóm trên tập test khóa",
        appendix_i(chosen, f"{test['documents']} CV của tập test khóa, mở một lần"), paths["test"].name, None, "rendered")

    for key, title, file, render in (
            ("fairness", "Mục 3.10. Chênh lệch giữa các nhóm nền", "fairness.md", fairness.render),
            ("sensitivity_tier0", "Mục 3.10. Phân tích proxy và độ bền, Tầng 0", "sensitivity.md", sensitivity.render),
            ("sensitivity_tier1", "Mục 3.10. Phân tích proxy và độ bền, Tầng 1", "sensitivity.md", sensitivity.render),
            ("sensitivity_tier3", "Mục 3.10. Phân tích proxy và độ bền, Tầng 3", "sensitivity.md", sensitivity.render),
            ("sensitivity_branch_e", "Mục 3.10. Phân tích proxy và độ bền, Nhánh E", "sensitivity.md", sensitivity.render)):
        if key not in paths:
            index.append({"file": None, "title": title, "run": "—", "commit": "", "check": "no run yet"})
            continue
        result, run_config, environment = (
            json.loads((paths[key] / "results.json").read_text(encoding="utf-8")),
            yaml.safe_load((paths[key] / "config.yaml").read_text(encoding="utf-8")),
            json.loads((paths[key] / "environment.json").read_text(encoding="utf-8")))
        if result["manifest_sha256"] != dev.manifest_sha256:
            raise TableMismatch(f"{paths[key].name} evaluated another manifest")
        add(f"{key.replace('_', '-')}.md", title, same(render(result, run_config), paths[key] / file), paths[key].name,
            environment.get("git_commit"), "rendered")
    title = "Mục 3.10. Chuyên gia chấm khuyến nghị"
    if "recommendations" in paths:
        stats = json.loads((paths["recommendations"] / "results.json").read_text(encoding="utf-8"))
        add("recommendations.md", title, recommendation_review.render(stats), paths["recommendations"].name, None, "rendered")
    else:
        index.append({"file": None, "title": title, "run": "—", "commit": "", "check": "needs the expert's ratings"})
    index += [{"file": None, "title": title, "run": "—", "commit": "", "check": reason} for title, reason in config["without_data"].items()]
    return tables, index


def render_index(dev: DevSet, index: list[dict]) -> str:
    lines = [f"# Thesis tables from {dev.version}", "", f"Manifest SHA-256: `{dev.manifest_sha256}`.", "",
             "| Table | File | Run | Commit | Check |", "|---|---|---|---|---|"]
    for row in index:
        file = f"[{row['file']}]({row['file']})" if row["file"] else "—"
        lines.append(f"| {row['title']} | {file} | {row['run']} | {row['commit'] or '—'} | {row['check']} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, help="output directory (default: the config's output)")
    args = parser.parse_args()
    config = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    tables, index = build(dev, config)
    out = args.out or baselines._path(config["output"])
    out.mkdir(parents=True, exist_ok=True)
    for name, text in tables.items():
        (out / name).write_text(text, encoding="utf-8")
    report = render_index(dev, index)
    (out / "index.md").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
