import json
from pathlib import Path

import numpy as np
import pytest

from cv_analyzer.annotation.framework import from_seed
from cv_analyzer.annotation.llm import AnnotatorProfile, LlmUnavailable
from cv_analyzer.research import tier3
from cv_analyzer.research.dataset import GROUPS
from cv_analyzer.research.eval.data import DevSet

REPO = Path(__file__).resolve().parents[3]
FRAMEWORK = from_seed()
ACTION = "Tích hợp API mô hình ngôn ngữ vào quy trình phân loại phiếu hỗ trợ"
PROFILE = AnnotatorProfile(name="tier3", base_url="http://llm.test/v1", model="third-model", api_key="",
                           prompt_version=tier3.PROMPT_VERSION)
CONFIG = {
    "evaluation": {"folds": 3, "seeds": [11], "bootstrap": 20, "bootstrap_seed": 1,
                   "learnable_groups": ["FOUNDATION", "DATA", "APPLICATION", "TOOLS", "FUTURE_OF_WORK"],
                   "reference": "tier0"},
    "tier0": {"lexicon": str(REPO / "data/dictionary/cv-lexicon-v1.yaml")},
    "tier3": {"repeats": 2, "modes": ["zero_shot", "few_shot"], "shots": 2, "shot_max_chars": 2000, "workers": 2,
              "price_per_million": {"input": 1.0, "output": 2.0}},
}


def record(n: int, application: int) -> dict:
    text = f"Hồ sơ số {n}\n\nKINH NGHIỆM\n- {ACTION} cho dự án {n}.\n" if application else f"Hồ sơ số {n}\n\nKINH NGHIỆM\n- Bán hàng.\n"
    start = text.find(ACTION)
    gold = {g: {"level": 0, "spans": []} for g in GROUPS}
    if application:
        gold["APPLICATION"] = {"level": application, "spans": [
            {"start": start, "end": start + len(ACTION), "section": "EXPERIENCE", "indicator": "APPLICATION.1.1"}]}
    return {"id": f"doc-{n:02d}", "text": text, "sections": [], "preprocessing_version": "pp-v1", "gold": gold,
            "annotations": [{"annotator_id": "llm:A", "model": "annotator-model"}]}


def dev_set(records: list[dict]) -> DevSet:
    labels = np.array([[r["gold"][g]["level"] for g in GROUPS] for r in records])
    return DevSet("test-ds", "0" * 64, records, labels, np.array([r["id"] for r in records]),
                  np.array(["train"] * len(records)))


def reply(levels: dict, quote: str = ACTION, **extra) -> str:
    return json.dumps({"groups": [{"group": g, "level": levels.get(g, 0), "confidence": 0.8, "rationale": "",
                                   "rationale_span": [{"quote": quote, "indicator": f"{g}.1.1"}] if levels.get(g) else [],
                                   "missing_indicators": [f"{g}.1.1"] if not levels.get(g) else [], **extra}
                                  for g in GROUPS]}, ensure_ascii=False)


def client(tmp_path, complete_fn):
    return tier3.CachedClient(PROFILE, tmp_path / "cache", complete_fn=complete_fn, sleep=lambda s: None)


def test_examples_start_with_an_empty_cv_then_add_new_levels():
    records = [record(n, level) for n, level in enumerate([0, 1, 1, 2, 0])]
    labels = dev_set(records).labels
    chosen = tier3.choose_examples(records, labels, shots=3, max_chars=2000, seed=0)
    assert labels[chosen[0]].max() == 0
    assert sorted(labels[i].max() for i in chosen[1:]) == [1, 2]
    assert tier3.choose_examples(records, labels, shots=3, max_chars=10, seed=0) == []


def test_check_locates_quotes_and_counts_hallucinated_ones():
    text = record(1, 1)["text"]
    raw = json.loads(reply({"APPLICATION": 1, "TOOLS": 1}))
    raw["groups"][5]["rationale_span"] = [{"quote": "Dùng ChatGPT viết báo cáo", "indicator": "TOOLS.1.1"}]
    raw["groups"][0]["confidence"] = 1.5
    raw["groups"][1]["missing_indicators"] = ["DATA.1.1", "NOT.A.CODE"]
    raw["groups"] = [g for g in raw["groups"] if g["group"] != "ETHICS"]
    checked = tier3.check(json.dumps(raw), FRAMEWORK, text)
    groups = checked["groups"]
    assert groups["APPLICATION"]["spans"] == [(text.find(ACTION), text.find(ACTION) + len(ACTION))]
    assert groups["TOOLS"]["level"] == 1 and groups["TOOLS"]["hallucinated"] == 1 and groups["TOOLS"]["spans"] == []
    assert groups["FOUNDATION"]["confidence"] is None
    assert groups["DATA"]["missing_indicators"] == ["DATA.1.1"]
    assert groups["ETHICS"]["level"] is None and not checked["valid"] and checked["parsed"]


def test_label_repairs_once_and_invalid_cells_become_level_zero(tmp_path):
    replies = iter(["not json", "```json\n" + reply({"APPLICATION": 1}) + "\n```"])
    outcome = tier3.label(client(tmp_path, lambda p, c: (next(replies), {"prompt_tokens": 10, "completion_tokens": 5})),
                          FRAMEWORK, record(1, 1), [], repeat=0)
    assert outcome["attempts"] == 2 and outcome["valid"] and not outcome["valid_first"]
    assert outcome["usage"] == {"prompt_tokens": 20, "completion_tokens": 10}
    failed = tier3.label(client(tmp_path, lambda p, c: ("nope", {})), FRAMEWORK, record(2, 0), [], repeat=0)
    levels, confidence = tier3.arrays([failed])
    assert not failed["valid"] and levels.sum() == 0 and confidence.sum() == 0


def test_client_retries_outages_and_caches_replies(tmp_path):
    calls = []

    def flaky(profile, conversation):
        calls.append(1)
        if len(calls) < 3:
            raise LlmUnavailable("status 429")
        return reply({}), {"prompt_tokens": 1}

    cached = client(tmp_path, flaky)
    conversation = tier3.messages(FRAMEWORK, "CV")
    first = cached(conversation, repeat=0)
    assert len(calls) == 3 and not first["cached"]
    assert cached(conversation, repeat=0)["cached"] and len(calls) == 3
    cached(conversation, repeat=1)
    assert len(calls) == 4


def test_run_refuses_identifiers_and_annotator_models_before_sending(tmp_path):
    sent = []
    records = [record(n, n % 2) for n in range(9)]
    records[4]["text"] += "Liên hệ: an.nguyen@gmail.com\n"
    with pytest.raises(tier3.Tier3Error, match="not safe"):
        tier3.run(CONFIG, dev_set(records), FRAMEWORK, client(tmp_path, lambda p, c: sent.append(c)))
    records = [record(n, n % 2) for n in range(9)]
    records[3]["preprocessing_version"] = None
    with pytest.raises(tier3.Tier3Error, match="not safe"):
        tier3.run(CONFIG, dev_set(records), FRAMEWORK, client(tmp_path, lambda p, c: sent.append(c)))
    annotator = tier3.CachedClient(AnnotatorProfile(name="tier3", base_url="http://llm.test/v1", model="annotator-model",
                                                    api_key="", prompt_version=tier3.PROMPT_VERSION), tmp_path / "c")
    with pytest.raises(tier3.Tier3Error, match="grading its own labels"):
        tier3.run(CONFIG, dev_set([record(n, n % 2) for n in range(9)]), FRAMEWORK, annotator)
    assert sent == []


def test_run_never_shows_a_cv_as_its_own_example_and_reports_operations(tmp_path):
    records = [record(n, [0, 1, 2][n % 3]) for n in range(12)]
    shown = []

    def fake(profile, conversation):
        examples, target = conversation[1]["content"].rsplit("\n\nCV:\n<cv>\n", 1)
        if "Example 1:" in examples:
            shown.append(target.split("\n")[0] + "\n" not in examples)
        level = 1 if ACTION in target else 0
        return reply({"APPLICATION": level}), {"prompt_tokens": 1000, "completion_tokens": 100}

    result, raw = tier3.run(CONFIG, dev_set(records), FRAMEWORK, client(tmp_path, fake), log=lambda *a, **k: None)
    assert all(shown) and len(shown) == 12 * 2
    assert raw["models"]["tier3-few_shot"]["levels"].shape == (2, 12, 7)
    ops = result["operations"]["zero_shot"]
    assert ops["json_valid_first"] == 1.0 and ops["stability_all_repeats"] == 1.0
    assert ops["cost_per_cv_usd"] == pytest.approx((1000 * 1.0 + 100 * 2.0) / 1e6)
    assert ops["hallucinated_quote_rate"] == 0.0 and ops["right_level_wrong_span_rate"] == 0.0
    assert set(result["models"]) == {"tier0", "tier3-zero_shot", "tier3-few_shot"}
    table = tier3.table_3_6(result, {"tier3": {"model": "m", "base_url": "http://llm.test/v1", "temperature": 0.2,
                                                "repeats": 2, "shots": 2}}, 12)
    assert "| Zero-shot |" in table and "$0.0012" in table


def test_system_prompt_asks_for_the_thesis_fields_under_guide_v4():
    system = tier3.system_prompt()
    for field in ("level", "rationale_span", "confidence", "missing_indicators", "cv-guide-v4", "OpenCV/cv2"):
        assert field in system


def test_repeats_get_their_own_seed_and_reported_cost_and_provider_are_kept(tmp_path):
    seeds = []

    def fake(profile, conversation):
        seeds.append(profile.seed)
        return reply({}), {"prompt_tokens": 100, "completion_tokens": 10, "cost": 0.002, "provider": "DeepInfra"}

    seeded = tier3.CachedClient(AnnotatorProfile(name="tier3", base_url="http://llm.test/v1", model="third-model",
                                                 api_key="", prompt_version=tier3.PROMPT_VERSION, seed=7),
                                tmp_path / "cache", complete_fn=fake)
    outcomes = [[tier3.label(seeded, FRAMEWORK, record(1, 0), [], repeat=r)] for r in range(3)]
    assert seeds == [7, 8, 9]
    assert outcomes[0][0]["cost_usd"] == 0.002 and outcomes[0][0]["providers"] == ["DeepInfra"]
    ops = tier3.operations(outcomes, [record(1, 0)], {"input": 1000.0, "output": 1000.0})
    assert ops["cost_per_cv_usd"] == pytest.approx(0.002) and ops["providers"] == {"DeepInfra": 3}


def test_complete_sends_extra_fields_and_reports_the_provider(monkeypatch):
    from cv_analyzer.annotation import llm
    sent = {}

    class Response:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 3}, "provider": "DeepInfra"}

    def post(url, json, headers, timeout):
        sent.update(json)
        return Response()

    monkeypatch.setattr(llm.httpx, "post", post)
    profile = AnnotatorProfile(name="tier3", base_url="http://llm.test/v1", model="m", api_key="", prompt_version="x",
                               max_tokens=16000, extra_body={"provider": {"order": ["deepinfra/fp8"]}})
    content, usage = llm.complete(profile, [])
    assert sent["provider"] == {"order": ["deepinfra/fp8"]} and sent["max_tokens"] == 16000
    assert usage == {"prompt_tokens": 3, "provider": "DeepInfra"}
