import json

import httpx
import pytest
from fastapi.testclient import TestClient

from cv_analyzer.annotation import AnnotationError, annotate, llm, load_profiles
from cv_analyzer.annotation.align import locate
from cv_analyzer.annotation.framework import from_seed
from cv_analyzer.annotation.guard import residual_identifiers
from cv_analyzer.annotation.llm import AnnotatorProfile, LlmUnavailable
from cv_analyzer.annotation.prompts import PROMPT_VERSIONS, messages
from cv_analyzer.app import main
from cv_analyzer.preprocessing import preprocess_text

FRAMEWORK = from_seed()
CV = """[NAME]
Email: [EMAIL]

KINH NGHIỆM LÀM VIỆC
Data Analyst - Công ty ABC (2022 - 2024)
- Tích hợp API mô hình ngôn ngữ vào quy trình phân loại phiếu hỗ trợ,
  so sánh tỷ lệ lỗi với quy trình thủ công trước khi triển khai.
- Dùng ChatGPT để soạn mô tả sản phẩm và kiểm tra lại từng kết quả.

KỸ NĂNG
ChatGPT, Python, Power BI
"""
PROFILE = AnnotatorProfile(name="A", base_url="http://llm.test/v1", model="test-model", api_key="",
                           prompt_version="rubric-v1")


def reply(groups):
    return json.dumps({"groups": groups}, ensure_ascii=False)


def all_groups(**levels):
    return [{"group": g["code"], "level": levels.get(g["code"], 0), "evidence": [], "rationale": ""}
            for g in FRAMEWORK["groups"]]


def test_locate_tolerates_llm_copying_habits():
    text = "Tích hợp API mô hình ngôn ngữ vào quy trình,\n  so sánh tỷ lệ lỗi với quy trình thủ công."
    start, end = locate(text, "Tích hợp API mô hình ngôn ngữ vào quy trình, so sánh tỷ lệ lỗi")
    assert text[start:end].startswith("Tích hợp") and text[start:end].endswith("tỷ lệ lỗi")
    assert locate(text, "“so sánh tỷ lệ lỗi với quy trình thủ công.”") is not None
    start, end = locate(text, "Tích hợp API ... quy trình thủ công")
    assert text[start:end].endswith("quy trình thủ công")
    assert locate(text, "Tích hợp API vào quy trình phân loại") is None
    assert locate(text, "API") is None  # too short to be evidence


def test_guard_finds_identifiers_left_in_text():
    assert residual_identifiers(CV) == []
    assert residual_identifiers(CV + "\nLiên hệ: an.nguyen@gmail.com, 0912 345 678") == ["EMAIL", "PHONE"]
    # Text from the real preprocessing passes the guard.
    assert residual_identifiers(preprocess_text("Nguyễn Văn An\nEmail: an@gmail.com\nSĐT 0912345678\n\n" + CV).text) == []


def test_annotate_locates_quotes_and_flags_problems():
    groups = all_groups(APPLICATION=2, TOOLS=1, DATA=1, ETHICS=5)
    groups[3]["evidence"] = [{"quote": "Tích hợp API mô hình ngôn ngữ vào quy trình phân loại phiếu hỗ trợ, so sánh "
                                       "tỷ lệ lỗi với quy trình thủ công", "indicator": "APPLICATION.2.1"}]
    groups[5]["evidence"] = [{"quote": "Dùng ChatGPT để soạn mô tả sản phẩm và kiểm tra lại từng kết quả.",
                              "indicator": "NOT.A.CODE"}]
    groups[1]["evidence"] = [{"quote": "Phân tích dữ liệu bán hàng bằng PyTorch", "indicator": "DATA.1.1"}]
    groups = [g for g in groups if g["group"] != "FUTURE_OF_WORK"]
    calls = []

    def fake(profile, conversation):
        calls.append(conversation)
        return reply(groups), {"prompt_tokens": 10, "completion_tokens": 5}

    document = preprocess_text(CV)
    result = annotate(document.document(), FRAMEWORK, PROFILE, "cv-guide-v1", complete_fn=fake)
    labels = {label["group"]: label for label in result["labels"]}
    assert [label["group"] for label in result["labels"]] == [g["code"] for g in FRAMEWORK["groups"]]
    application = labels["APPLICATION"]
    span = application["spans"][0]
    assert application["level"] == 2 and application["issues"] == []
    assert document.text[span["start"]:span["end"]].startswith("Tích hợp API") and span["section"] == "EXPERIENCE"
    assert span["indicator"] == "APPLICATION.2.1"
    assert labels["TOOLS"]["spans"][0]["indicator"] is None and labels["TOOLS"]["issues"] == ["unknown_indicator"]
    assert labels["DATA"]["issues"] == ["missing_span", "quote_not_found"]
    assert labels["ETHICS"]["level"] is None and labels["ETHICS"]["issues"] == ["invalid_level"]
    assert labels["FUTURE_OF_WORK"] == {"group": "FUTURE_OF_WORK", "level": None, "spans": [], "rationale": "",
                                        "issues": ["missing_group"]}
    assert result["model"] == "test-model" and result["prompt_version"] == "rubric-v1"
    assert result["usage"] == {"prompt_tokens": 10, "completion_tokens": 5} and len(calls) == 1
    assert "api_key" not in json.dumps(result)


def test_annotate_repairs_once_then_gives_up():
    replies = iter(["Here are the labels: not json", "```json\n" + reply(all_groups()) + "\n```"])
    result = annotate({"text": CV}, FRAMEWORK, PROFILE, "cv-guide-v1",
                      complete_fn=lambda p, c: (next(replies), {}))
    assert result["attempts"] == 2 and all(label["level"] == 0 for label in result["labels"])
    with pytest.raises(AnnotationError, match="llm_invalid_output"):
        annotate({"text": CV}, FRAMEWORK, PROFILE, "cv-guide-v1", complete_fn=lambda p, c: ("nope", {}))


def test_annotate_refuses_identifiers_and_reports_outages():
    sent = []
    with pytest.raises(AnnotationError, match="pii_residue"):
        annotate({"text": CV + "an.nguyen@gmail.com"}, FRAMEWORK, PROFILE, "cv-guide-v1",
                 complete_fn=lambda p, c: sent.append(c))
    assert sent == []

    def down(profile, conversation):
        raise LlmUnavailable("status 500")
    with pytest.raises(AnnotationError, match="llm_unavailable"):
        annotate({"text": CV}, FRAMEWORK, PROFILE, "cv-guide-v1", complete_fn=down)


def test_prompts_carry_the_framework_and_guideline():
    for version in PROMPT_VERSIONS:
        system, user = messages(version, "cv-guide-v1", FRAMEWORK, CV)
        assert "cv-guide-v1" in system["content"] and "APPLICATION.2.1" in user["content"]
        assert user["content"].endswith(CV + "\n</cv>")
    assert messages("rubric-v1", "g", FRAMEWORK, CV) != messages("evidence-v1", "g", FRAMEWORK, CV)


def test_profiles_from_environment():
    shared = {"CV_LLM_BASE_URL": "http://vllm:8000/v1/", "CV_LLM_MODEL": "gpt-oss-20b", "CV_LLM_API_KEY": "k"}
    profiles = load_profiles(shared)
    assert (profiles["A"].prompt_version, profiles["B"].prompt_version) == ("rubric-v1", "evidence-v1")
    assert profiles["A"].base_url == "http://vllm:8000/v1" and profiles["A"].public()["endpoint_host"] == "vllm"
    assert "k" not in json.dumps(profiles["A"].public())
    assert load_profiles({}) == {}
    with pytest.raises(ValueError, match="independent"):
        load_profiles({**shared, "CV_ANNOTATOR_B_PROMPT": "rubric-v1"})
    assert load_profiles({**shared, "CV_ANNOTATOR_B_PROMPT": "rubric-v1", "CV_ANNOTATOR_B_MODEL": "other"})["B"].model == "other"


def test_api_annotate(monkeypatch):
    client = TestClient(main.app)
    body = {"annotator": "A", "guideline_version": "cv-guide-v1", "framework": FRAMEWORK, "document": {"text": CV}}
    monkeypatch.setattr(main, "load_profiles", lambda: {})
    assert client.post("/annotate", json=body).json() == {"error": "annotator_not_configured"}
    monkeypatch.setattr(main, "load_profiles", lambda: {"A": PROFILE})
    requests = []

    def post(url, json, headers, timeout):
        requests.append((url, json))
        return httpx.Response(200, json={"choices": [{"message": {"content": reply(all_groups())}}],
                                         "usage": {"total_tokens": 3}})
    monkeypatch.setattr(llm.httpx, "post", post)
    response = client.post("/annotate", json=body)
    assert response.status_code == 200 and len(response.json()["labels"]) == 7
    url, payload = requests[0]
    assert url == "http://llm.test/v1/chat/completions" and payload["model"] == "test-model"
    assert payload["temperature"] == 0 and payload["seed"] == 7 and payload["response_format"] == {"type": "json_object"}
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: httpx.Response(429))
    assert client.post("/annotate", json=body).json() == {"error": "llm_unavailable"}
    response = client.post("/annotate", json={**body, "document": {"text": CV + " an@gmail.com"}})
    assert response.status_code == 422 and response.json() == {"error": "pii_residue"}
