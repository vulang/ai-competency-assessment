import hashlib
import json
import random
from collections import Counter

import httpx
import pytest

from cv_analyzer.annotation.framework import from_seed
from cv_analyzer.annotation.llm import AnnotatorProfile
from cv_analyzer.preprocessing import preprocess_bytes
from cv_analyzer.research import eda, iaa, public_resumes, splits, synthetic_llm
from cv_analyzer.research.dataset import GROUPS

A = [0, 1, 2, 3, 0, 1, 2, 2, 0, 3, 1, 0]
B = [0, 1, 1, 3, 1, 1, 2, 3, 0, 2, 0, 0]
WORDS = ("mô hình dữ liệu kiểm thử triển khai đánh giá quy trình hệ thống ứng dụng phân tích báo cáo nhóm sản phẩm "
         "khách hàng tối ưu python pytorch sql api docker dashboard pipeline chatbot").split()


def test_agreement_statistics_match_reference_implementations():
    # Reference values from the krippendorff package and scikit-learn for the same data.
    assert iaa.krippendorff_alpha_ordinal(list(zip(A, B))) == pytest.approx(0.82993, abs=1e-4)
    assert iaa.quadratic_kappa(A, B) == pytest.approx(0.82143, abs=1e-4)
    assert iaa.cohen_kappa([x == 0 for x in A], [x == 0 for x in B]) == pytest.approx(0.625)
    assert iaa.quadratic_kappa([2, 2], [2, 2]) == 1.0
    assert iaa.krippendorff_alpha_ordinal([(1, 1), (1, 1)]) == 1.0


def label(group, level, spans=(), issues=()):
    return {"group": group, "level": level, "spans": list(spans), "rationale": "", "issues": list(issues)}


def record(doc_id, pseudo, source="A", levels_a=None, levels_b=None, text=None, reviewed=False, seed=0, state=None):
    rng = random.Random(seed or doc_id)
    # Half of the words are unique to the document, so random fixtures are not near-duplicates.
    text = text or " ".join(rng.choice(WORDS) if k % 2 else f"t{rng.randrange(10 ** 6)}" for k in range(120))
    levels_a = levels_a or {g: 0 for g in GROUPS}
    levels_b = levels_b or levels_a
    span = {"start": 0, "end": 20, "section": "EXPERIENCE", "indicator": None}
    annotations = [{"annotator_id": f"llm:{x}", "model": f"m-{x}", "prompt_version": "p", "labels": [
        label(g, lv, [span] if lv else []) for g, lv in levels.items()]} for x, levels in (("A", levels_a), ("B", levels_b))]
    gold = {}
    for g in GROUPS:
        reason = iaa.needs_adjudication(label(g, levels_a[g], [span] if levels_a[g] else []),
                                        label(g, levels_b[g], [span] if levels_b[g] else []))
        level = None if reason else min(levels_a[g], levels_b[g])
        gold[g] = {"level": level, "spans": [span] if level else [], "resolution": "pending" if reason else "agreed",
                   "needs_adjudication": reason}
    pending = any(v["level"] is None for v in gold.values())
    return {"id": doc_id, "pseudo_id": pseudo, "source": source, "is_synthetic": source == "D", "status": "Ready",
            "text": text, "sections": [{"label": "EXPERIENCE", "start": 0, "end": len(text)}],
            "languages": {"primary": "vi", "bilingual": False}, "annotations": annotations, "gold": gold,
            "state": state or ("needs_adjudication" if pending else "complete"), "human_reviewed": reviewed,
            "framework_version": "cv-v1", "guideline_version": "cv-guide-v1", "preprocessing_version": "pp-v1"}


def test_iaa_report_and_table_3_2():
    records = []
    for i, (a, b) in enumerate(zip(A, B)):
        levels_a = {g: a if g == "DATA" else 0 for g in GROUPS}
        levels_b = {g: b if g == "DATA" else 0 for g in GROUPS}
        records.append(record(f"d{i:02d}", f"p{i}", levels_a=levels_a, levels_b=levels_b))
    records.append(record("b00", "pb", source="B"))
    result = iaa.report(records, "A", iterations=50, seed=1)
    assert result["agreement"]["by_group"]["DATA"]["qwk"] == pytest.approx(0.82143, abs=1e-4)
    assert result["agreement"]["documents"] == 12 and result["documents"]["by_source"] == {"A": 12}
    # Pairs (0, 1) and (1, 0) disagree on evidence; none differ by two levels.
    assert result["agreement"]["adjudication"]["reasons"] == {"evidence_disagreement": 2}
    assert result["gold"]["documents"] == 10 and result["agreement"]["span_token_f1"] == 1.0
    assert "qwk.DATA" in result["confidence_intervals"]
    table = iaa.table_3_2(result)
    assert "| Chỉ số | Nền tảng |" in table and "| QWK (A–B) |" in table and "not between people" in table


def test_split_keeps_people_and_near_duplicates_together_and_locks_test():
    records = [record(f"a{i:02d}", f"p{i // 2}", seed=i + 1) for i in range(40)]  # two CVs per person
    copy = record("b-copy", "pb", source="B", text=records[0]["text"].replace("python", "Python") + " thêm")
    records += [copy, record("d00", "pd", source="D", seed=99), record("c00", "pc", source="C", seed=98),
                record("a-open", "px", seed=97, state="needs_adjudication")]
    manifest, data = splits.build(records, "test-v1", test_ratio=0.3, val_ratio=0.2)
    placed = {d["id"]: d for d in manifest["documents"]}
    assert splits.check(manifest) == [f"{d['id']}: test CV without human review"
                                      for d in manifest["documents"] if d["split"] == "test"]
    for i in range(0, 40, 2):
        assert placed[f"a{i:02d}"]["split"] == placed[f"a{i + 1:02d}"]["split"]
    assert {"a": "a00", "b": "b-copy", "method": "jaccard"} in manifest["near_duplicate_pairs"]
    if placed["a00"]["split"] == "train":
        assert placed["b-copy"]["split"] == "train"
    else:
        assert "b-copy" not in placed
    assert placed["d00"]["split"] == "train" and placed["c00"]["split"] == "pretrain"
    assert {"id": "a-open", "source": "A", "reason": "needs_adjudication"} in manifest["excluded"]
    test_ids = sorted(d["id"] for d in manifest["documents"] if d["split"] == "test")
    assert test_ids and {d["source"] for d in manifest["documents"] if d["split"] in ("val", "test")} == {"A"}
    assert sorted(r["id"] for r in data["test"]) == test_ids

    # Review the test CVs, lock, and rebuild with more data: the test set does not move.
    reviewed = [dict(r, human_reviewed=r["id"] in test_ids) for r in records]
    manifest, _ = splits.build(reviewed, "test-v1", test_ratio=0.3, val_ratio=0.2)
    assert splits.check(manifest) == []
    test = [(d["id"], d["text_sha256"]) for d in manifest["documents"] if d["split"] == "test"]
    lock = {"test_ids": sorted(i for i, _ in test), "test_sha256": splits.lock_digest(test)}
    grown = reviewed + [record(f"n{i:02d}", f"q{i}", seed=200 + i) for i in range(30)]
    rebuilt, _ = splits.build(grown, "test-v2", test_ratio=0.3, val_ratio=0.2, lock=lock)
    assert sorted(d["id"] for d in rebuilt["documents"] if d["split"] == "test") == lock["test_ids"]
    assert splits.check(rebuilt, lock) == []

    # The check catches a synthetic CV in validation, a person split across sets and a changed test text.
    tampered = json.loads(json.dumps(rebuilt))
    moved = next(d for d in tampered["documents"] if d["id"] == "d00")
    moved["split"] = "val"
    tampered["documents"][0]["text_sha256"] = "0" * 64 if tampered["documents"][0]["split"] == "test" else \
        tampered["documents"][0]["text_sha256"]
    first_train = next(d for d in tampered["documents"] if d["split"] == "train" and d["source"] == "A")
    first_train["pseudo_id"] = next(d for d in tampered["documents"] if d["split"] == "test")["pseudo_id"]
    problems = splits.check(tampered, lock)
    assert "d00: source D in val" in problems
    assert any(p.startswith("pseudonym") for p in problems)


def test_split_can_evaluate_on_public_resumes_and_keeps_a_resume_with_its_translation():
    def public(doc_id, origin, seed, **kwargs):
        return dict(record(doc_id, f"import-{doc_id}", source="B", seed=seed, **kwargs),
                    provenance=json.dumps({"origin": origin}))
    records = [public(f"b{i:02d}", f"djinni:{i // 2}", i + 1) for i in range(40)]  # a resume and its translation
    records += [record("d00", "pd", source="D", seed=99) | {"is_synthetic": True}]
    with pytest.raises(ValueError):
        splits.build(records, "v", eval_sources=["A", "D"])
    default, _ = splits.build(records, "v", test_ratio=0.3, val_ratio=0.2)
    assert {d["split"] for d in default["documents"]} == {"train"}  # without real CVs, nothing to evaluate on

    manifest, _ = splits.build(records, "v", test_ratio=0.3, val_ratio=0.2, eval_sources=["A", "B"])
    placed = {d["id"]: d for d in manifest["documents"]}
    assert manifest["policy"] == {"eval_sources": ["A", "B"]}
    assert {d["split"] for d in manifest["documents"] if d["source"] == "B"} == {"train", "val", "test"}
    for i in range(0, 40, 2):
        assert placed[f"b{i:02d}"]["split"] == placed[f"b{i + 1:02d}"]["split"]
        assert placed[f"b{i:02d}"]["origin"] == f"djinni:{i // 2}"
    assert placed["d00"]["split"] == "train"
    reviewed = [dict(r, human_reviewed=True) for r in records]
    manifest, _ = splits.build(reviewed, "v", test_ratio=0.3, val_ratio=0.2, eval_sources=["A", "B"])
    assert splits.check(manifest) == []

    test = [(d["id"], d["text_sha256"]) for d in manifest["documents"] if d["split"] == "test"]
    lock = {"test_ids": sorted(i for i, _ in test), "test_sha256": splits.lock_digest(test), "eval_sources": ["A", "B"]}
    with pytest.raises(ValueError):
        splits.build(reviewed, "v", lock=lock)  # a locked test set keeps its evaluation sources
    tampered = json.loads(json.dumps(manifest))
    first = next(d for d in tampered["documents"] if d["split"] == "test")
    second = next(d for d in tampered["documents"] if d["origin"] == first["origin"] and d is not first)
    second["split"], second["group"] = "train", "elsewhere"
    tampered["policy"] = {"eval_sources": ["A"]}
    problems = splits.check(tampered)
    assert f"origin {first['origin']} spans ['test', 'train']" in problems
    assert f"{first['id']}: source B in {first['split']}" in problems


def test_split_keeps_development_documents_out_of_test(tmp_path):
    records = [record(f"a{i:02d}", f"p{i}", seed=i + 1, reviewed=True) for i in range(40)]
    plain, _ = splits.build(records, "v", test_ratio=0.3, val_ratio=0.2)
    test_ids = sorted(d["id"] for d in plain["documents"] if d["split"] == "test")
    barred = test_ids[:3] + [next(d["id"] for d in plain["documents"] if d["split"] == "train")]

    manifest, _ = splits.build(records, "v", test_ratio=0.3, val_ratio=0.2, not_in_test=barred)
    placed = {d["id"]: d["split"] for d in manifest["documents"]}
    assert all(placed[i] in ("train", "val") for i in barred)
    # Only the barred documents move: the rest of the test set is the same.
    assert sorted(i for i, s in placed.items() if s == "test") == test_ids[3:]
    assert manifest["policy"] == {"eval_sources": ["A"], "not_in_test": sorted(barred)}
    assert splits.check(manifest) == []

    tampered = json.loads(json.dumps(manifest))
    next(d for d in tampered["documents"] if d["id"] == barred[0])["split"] = "test"
    assert f"{barred[0]}: in test, but kept out of it by policy" in splits.check(tampered)
    lock = {"test_ids": test_ids, "test_sha256": "0" * 64}
    with pytest.raises(ValueError):
        splits.build(records, "v", lock=lock, not_in_test=barred)

    pilot = tmp_path / "pilot.json"
    pilot.write_text(json.dumps({"seed": 7, "documents": [{"document_id": "x1"}, {"document_id": "x2"}]}))
    review = tmp_path / "review.json"
    review.write_text(json.dumps({"documentIds": ["x3"], "reason": "test_split"}))
    plain_list = tmp_path / "ids.json"
    plain_list.write_text(json.dumps(["x4"]))
    assert [splits.read_ids(p) for p in (pilot, review, plain_list)] == [["x1", "x2"], ["x3"], ["x4"]]
    empty = tmp_path / "empty.json"
    empty.write_text("[]")
    with pytest.raises(ValueError):
        splits.read_ids(empty)


def test_public_resumes_sampling_and_faithful_translation(tmp_path):
    roles = ["Data Science", "QA", "Artist"]
    rows = [{"id": f"r{k}", "Primary Keyword": roles[k % 3], "Position": "3 years of exp || Python || Data Scientist",
             "CV": ("Built a churn model with scikit-learn. " if roles[k % 3] == "Data Science" and k % 2
                    else "Wrote test plans for the web shop. ") * 20,
             "Highlights": "Reduced churn by 5%", "Moreinfo": "Contact me at jane.doe@mail.com. " + "Worked on ETL. " * 20,
             "English Level": "upper", "Experience Years": 3.0} for k in range(1000)]
    rows.append(dict(rows[0], id="short", CV="Too short."))
    candidates = public_resumes.candidates_from_rows(rows, {"Data Science", "QA"})
    assert len(candidates) == 667 and not any(c["id"] == "short" for c in candidates)
    chosen, shortfall = public_resumes.sample(candidates, {"Data Science": 4, "QA": 3}, seed=1, ai_share=0.5)
    assert Counter(c["Primary Keyword"] for c in chosen) == {"Data Science": 4, "QA": 3} and shortfall == {}
    assert sum(c["_ai_mention"] for c in chosen if c["Primary Keyword"] == "Data Science") == 2
    assert not any(c["_ai_mention"] for c in chosen if c["Primary Keyword"] == "QA")  # topped up: QA never mentions AI here
    # The draw depends on the seed and the IDs only, not on the order of the file.
    again, _ = public_resumes.sample(candidates[::-1], {"Data Science": 4, "QA": 3}, seed=1, ai_share=0.5)
    assert [c["id"] for c in again] == [c["id"] for c in chosen]
    _, short = public_resumes.sample(candidates, {"Data Science": 400}, seed=1, ai_share=0.5)
    assert short == {"Data Science": 400 - 334}

    pa = pytest.importorskip("pyarrow")
    import pyarrow.parquet as pq
    path = tmp_path / "djinni.parquet"
    pq.write_table(pa.Table.from_pylist(rows), path)
    assert public_resumes.candidates_from_parquet(path, {"Data Science", "QA"}) == candidates  # RE2 agrees with re
    assert public_resumes.rows_by_id(path, ["r5", "r1"]) == [rows[5], rows[1]]
    row = rows[int(chosen[0]["id"][1:])]

    profile = AnnotatorProfile(name="translate", base_url="http://llm.test/v1", model="m-t", api_key="",
                               prompt_version="translate-v1")
    sent = []

    def faithful(_profile, messages):
        sent.append(messages[1]["content"])
        text = messages[1]["content"].split("CV:\n", 1)[1]
        for english, vietnamese in (("Worked on ETL.", "Đã xây dựng quy trình ETL."), ("Contact me at", "Liên hệ"),
                                    ("Built a churn model with", "Đã xây dựng mô hình dự báo khách hàng rời bỏ bằng"),
                                    ("Wrote test plans for the web shop.", "Đã viết kế hoạch kiểm thử cho cửa hàng trực tuyến.")):
            text = text.replace(english, vietnamese)
        return json.dumps({"text": text}, ensure_ascii=False), {"total_tokens": 9}
    content, provenance = public_resumes.prepare(row, 1, 0.0, profile, "rev", complete_fn=faithful)
    assert "jane.doe" not in sent[0] and "[EMAIL]" in sent[0]  # the LLM sees de-identified text only
    assert provenance["translated"] and provenance["language"] == "vi" and provenance["origin"] == f"djinni:{row['id']}"
    assert provenance["licence"] == "MIT" and len(json.dumps(provenance)) < 4096
    assert "Đã xây dựng quy trình ETL" in preprocess_bytes(content).text

    dropped = lambda _p, m: (json.dumps({"text": "Tóm tắt ngắn."}, ensure_ascii=False), {})
    with pytest.raises(ValueError, match="placeholders_changed"):
        public_resumes.prepare(row, 1, 0.0, profile, "rev", complete_fn=dropped)
    english, provenance = public_resumes.prepare(row, 1, 1.0, None, "rev")
    assert provenance["language"] == "en" and provenance["translator"] is None


def test_public_resumes_spot_check_with_limit_is_imported_by_the_next_upload_run(tmp_path):
    rows = [{"id": f"p{k}", "Primary Keyword": "QA" if k < 3 else "Design", "Position": "Engineer", "Highlights": "",
             "Moreinfo": "Wrote test plans for the web shop. " * 20} for k in range(5)]
    first = public_resumes.translate_all(tmp_path, rows, 1, 1.0, None, "rev", limit=2)
    assert first["prepared"] == 2 and first["remaining"] == 3
    assert sorted(p.name for p in tmp_path.glob("*.docx")) == ["djinni-p0-en.docx", "djinni-p3-en.docx"]  # one per role

    imported = {}

    def upload_fn(name, content, provenance):
        assert "file" not in provenance and "document_id" not in provenance and content[:2] == b"PK"
        imported[name] = provenance["record_id"]
        return f"doc-{len(imported)}"
    second = public_resumes.translate_all(tmp_path, rows, 1, 1.0, None, "rev", upload_fn=upload_fn)
    assert second["imported_earlier"] == 2 and second["prepared"] == 3 and second["remaining"] == 0
    assert sorted(imported.values()) == [f"p{k}" for k in range(5)]
    # Every profile is imported once: a further run has nothing left to import or prepare.
    third = public_resumes.translate_all(tmp_path, rows, 1, 1.0, None, "rev", upload_fn=upload_fn)
    assert third["imported_earlier"] == 0 and third["prepared"] == 0 and len(imported) == 5
    latest = public_resumes._read_log(tmp_path / "provenance.jsonl")
    assert all(record["document_id"].startswith("doc-") for record in latest.values())


def test_public_resumes_download_resumes_after_a_dropped_connection(tmp_path):
    content = bytes(range(256)) * 400
    ranges = []

    class Dropped(httpx.SyncByteStream):
        def __iter__(self):
            yield content[:30_000]
            raise httpx.RemoteProtocolError("peer closed connection")

    def handler(request):
        if "/tree/" in request.url.path:
            return httpx.Response(200, json=[{"path": public_resumes.PARQUET, "lfs": {
                "size": len(content), "oid": hashlib.sha256(content).hexdigest()}}])
        ranges.append(request.headers.get("Range"))
        if len(ranges) == 1:
            return httpx.Response(200, stream=Dropped())
        start = int(request.headers["Range"].split("=")[1].rstrip("-"))
        return httpx.Response(206, content=content[start:])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    path = public_resumes.download(tmp_path, "abc123", client=client, wait=lambda _: None)
    assert path.read_bytes() == content and ranges == [None, "bytes=30000-"]
    assert public_resumes.download(tmp_path, "abc123", client=client) == path and len(ranges) == 2  # cached

    corrupt = httpx.Client(transport=httpx.MockTransport(lambda r: handler(r) if "/tree/" in r.url.path
                                                         else httpx.Response(200, content=b"x" * len(content))))
    with pytest.raises(RuntimeError, match="SHA-256"):
        public_resumes.download(tmp_path / "other", "abc123", client=corrupt, wait=lambda _: None)
    assert not list((tmp_path / "other").iterdir())


def test_eda_flags_words_exclusive_to_one_level():
    records = []
    for i in range(30):
        level = 2 if i < 10 else 0
        text = " ".join(random.Random(i).choice(WORDS) for _ in range(80)) + (" kaggle" if level == 2 else "") + " python"
        records.append(record(f"e{i:02d}", f"pe{i}", text=text, levels_a={g: level if g == "DATA" else 0 for g in GROUPS}))
    result = eda.analyse(records, min_df=5, purity=0.9)
    flagged = {t["term"] for t in result["shortcut_candidates"]["DATA"]}
    assert "kaggle" in flagged and "python" not in flagged
    assert result["tool_document_frequency"]["A"]["Python"] > 0
    assert result["tokens"]["A"]["n"] == 30
    assert "Shortcut candidates" in eda.markdown(result)


def test_synthetic_llm_scenarios_cover_every_group_and_level():
    plans = synthetic_llm.scenarios(21, seed=3)
    assert {(p["focus"], p["levels"][p["focus"]]) for p in plans} == {(g, lv) for g in GROUPS for lv in (1, 2, 3)}
    framework = from_seed()
    profile = AnnotatorProfile(name="synth", base_url="http://llm.test/v1", model="m", api_key="", prompt_version="synth-v1")
    reply = json.dumps({"sections": [{"heading": "KINH NGHIỆM", "lines": ["Xây dựng pipeline dữ liệu cho chatbot."]},
                                     {"heading": "KỸ NĂNG", "lines": ["Python, SQL"]}]}, ensure_ascii=False)
    sent = []
    content, provenance = synthetic_llm.generate(plans[0], framework, profile, 3,
                                                 complete_fn=lambda p, m: (sent.append(m), (reply, {}))[1])
    assert "target level" in sent[0][1]["content"] and len(json.dumps(provenance)) < 4096
    result = preprocess_bytes(content)
    assert "Xây dựng pipeline dữ liệu" in result.text and "@example.org" not in result.text
    assert provenance["scenario"]["levels"] == plans[0]["levels"]
