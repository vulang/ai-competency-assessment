import json

import pytest

from cv_analyzer.research import silver_translate as st
from cv_analyzer.research import tier3

TEXT = "Data Scientist\n\nABOUT ME\nI built a churn model with Python. I deployed the model to production for a bank."
FIRST, SECOND = "built a churn model with Python", "deployed the model to production"
VI = ("Data Scientist\n\nGIỚI THIỆU BẢN THÂN\nTôi đã xây dựng mô hình dự đoán khách hàng rời bỏ bằng Python. "
      "Tôi đã triển khai mô hình lên môi trường sản xuất cho một ngân hàng.")
FIRST_VI, SECOND_VI = "xây dựng mô hình dự đoán khách hàng rời bỏ bằng Python", "triển khai mô hình lên môi trường sản xuất"


def span(text, quote, indicator):
    return {"start": text.index(quote), "end": text.index(quote) + len(quote), "indicator": indicator}


def document():
    return {"id": "a", "primary_keyword": "Data Science", "text": TEXT, "sections": [], "preprocessing_version": "pp-v1",
            "levels": {}, "evidence": {"DATA": [span(TEXT, SECOND, "DATA.2.1"), span(TEXT, FIRST, "DATA.1.1")],
                                       "APPLICATION": [span(TEXT, SECOND, "APPLICATION.2.1")]}}


def reply(text=VI, passages=(FIRST_VI, SECOND_VI)):
    return json.dumps({"text": text, "passages": list(passages)}, ensure_ascii=False)


def client(*replies):
    left = list(replies)
    calls = []

    def call(conversation, repeat):
        calls.append(conversation)
        return {"reply": left.pop(0), "usage": {"cost": 0.001}, "latency_s": 0.1}
    call.calls = calls
    return call


def test_evidence_moves_to_the_translated_words():
    translated, issues = st.read_reply(reply(), document())
    assert not issues and translated["language"] == "vi" and translated["sections"]
    words = {g: [(translated["text"][e["start"]:e["end"]], e["indicator"]) for e in spans] for g, spans in translated["evidence"].items()}
    assert words == {"DATA": [(SECOND_VI, "DATA.2.1"), (FIRST_VI, "DATA.1.1")], "APPLICATION": [(SECOND_VI, "APPLICATION.2.1")]}


def test_a_passage_is_found_after_the_text_is_normalised():
    text = VI.replace("mô hình lên", "mô hình tối ưu hoá lên")
    translated, issues = st.read_reply(reply(text, (FIRST_VI, SECOND_VI.replace("mô hình lên", "mô hình tối ưu hoá lên"))), document())
    assert not issues and "tối ưu hóa" in translated["text"]


@pytest.mark.parametrize("bad", ["not json", reply(passages=[FIRST_VI]), reply(passages=[FIRST_VI, "không có trong CV"]), reply(text=TEXT)])
def test_one_repair_then_left_out(bad):
    repaired = client(bad, reply())
    outcome = st.translate(repaired, document())
    assert outcome["document"] and outcome["first_issues"] and outcome["cost_usd"] == pytest.approx(0.002)
    assert repaired.calls[1][:2] == repaired.calls[0]
    assert st.translate(client(bad, bad), document())["document"] is None


def test_stops_at_the_cost_limit_and_refuses_unsafe_text():
    documents = [{**document(), "id": str(i)} for i in range(10)]
    with pytest.raises(SystemExit):
        st.translate_all(client(*[reply()] * 10), documents, 1, 0.004, log=lambda *a, **k: None)
    with pytest.raises(tier3.Tier3Error):
        st.translate_all(client(), [{**document(), "text": "Call me: someone@example.com"}], 1, 1.0)


def test_worksheet_and_score():
    translated, _ = st.read_reply(reply(), document())
    page = st.worksheet([(document(), translated)])
    assert f"<mark>{FIRST}</mark>" in page and f"<mark>{SECOND_VI}</mark>" in page
    trial = {"reviewed": ["a", "b"]}
    ratings = [{"id": "a", "verdict": "accept", "note": ""}, {"id": "b", "verdict": "meaning", "note": "x"}]
    assert st.score(trial, {"ratings": ratings}, 1)["passed"] and not st.score(trial, {"ratings": ratings}, 2)["passed"]
    with pytest.raises(SystemExit):
        st.score(trial, {"ratings": ratings[:1]}, 1)
    with pytest.raises(SystemExit):
        st.score(trial, {"ratings": [ratings[0], {**ratings[1], "verdict": None}]}, 1)
