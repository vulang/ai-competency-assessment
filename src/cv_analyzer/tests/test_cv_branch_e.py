import json

import httpx
import numpy as np
import pytest
import yaml

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")

from cv_analyzer.annotation.framework import from_seed  # noqa: E402
from cv_analyzer.research import branch_e, branch_e_silver, indicators, sensitivity, tier0, tier2  # noqa: E402
from cv_analyzer.research.dataset import GROUPS  # noqa: E402
from cv_analyzer.research.eval.data import DevSet  # noqa: E402

DATA = GROUPS.index("DATA")
APPLICATION = GROUPS.index("APPLICATION")


class WordTokenizer:
    """Deterministic whitespace tokenizer for tiny offline model tests."""

    cls_token_id, pad_token_id, sep_token_id = 0, 1, 2
    is_fast = False

    def __init__(self):
        self.vocab: dict[str, int] = {}

    def _ids(self, text: str) -> list[int]:
        return [self.vocab.setdefault(w.lower(), 3 + len(self.vocab) % 58) for w in text.split()]

    def __call__(self, text, text_pair=None, add_special_tokens=False, padding=False, truncation=False,
                 max_length=32, return_tensors=None, verbose=False):
        if isinstance(text, str):
            return {"input_ids": self._ids(text)[:max_length]}
        seqs = []
        for idx, item in enumerate(text):
            ids = [self.cls_token_id, *self._ids(item)]
            if text_pair is not None:
                ids += [self.sep_token_id, *self._ids(text_pair[idx])]
            ids = ids[:max_length - 1] + [self.sep_token_id]
            seqs.append(ids)
        width = max(len(s) for s in seqs)
        input_ids = np.full((len(seqs), width), self.pad_token_id, dtype=np.int64)
        mask = np.zeros((len(seqs), width), dtype=np.int64)
        for i, s in enumerate(seqs):
            input_ids[i, :len(s)] = s
            mask[i, :len(s)] = 1
        if return_tensors == "pt":
            return {"input_ids": torch.tensor(input_ids), "attention_mask": torch.tensor(mask)}
        return {"input_ids": input_ids.tolist(), "attention_mask": mask.tolist()}


def _tiny_roberta_config(max_length=24, num_labels=1):
    return transformers.RobertaConfig(
        vocab_size=64, hidden_size=16, num_hidden_layers=1, num_attention_heads=2,
        intermediate_size=32, max_position_embeddings=max_length + 4, pad_token_id=1,
        hidden_dropout_prob=0.0, attention_probs_dropout_prob=0.0, num_labels=num_labels,
    )


def _tiny_bio_encoder(max_length=24):
    cfg = _tiny_roberta_config(max_length=max_length)
    tok = WordTokenizer()

    def build():
        torch.manual_seed(0)
        return transformers.RobertaModel(cfg, add_pooling_layer=False)

    return tier2.Encoder("tiny-bio", {"max_length": max_length, "segment": False}, tok, build)


def _tiny_bi_encoder():
    torch.manual_seed(1)
    cfg = _tiny_roberta_config(max_length=32)
    return indicators.BiEncoder("tiny-bi", WordTokenizer(), transformers.RobertaModel(cfg, add_pooling_layer=False),
                                pooling="mean", max_length=32, batch_size=8, device="cpu")


def _tiny_reranker():
    torch.manual_seed(2)
    cfg = _tiny_roberta_config(max_length=32, num_labels=1)
    return indicators.CrossEncoder("tiny-rr", WordTokenizer(),
                                   transformers.RobertaForSequenceClassification(cfg),
                                   max_length=32, batch_size=8, device="cpu")


def _toy_branch_e_dev(n=18):
    records, labels = [], np.zeros((n, len(GROUPS)), dtype=int)
    for i in range(n):
        header = "SUMMARY"
        parts = ["Worked on office reports and meetings with clients."]
        gold = {g: {"level": 0, "spans": []} for g in GROUPS}
        if i % 2 == 0:
            sent = "Built data pipeline cleaning missing values with pandas and SQL."
            start = len(header) + 1 + len(parts[0]) + 1
            parts.append(sent)
            labels[i, DATA] = 1
            gold["DATA"] = {"level": 1, "spans": [{"start": start, "end": start + len(sent),
                                                   "section": "EXPERIENCE", "indicator": "DATA.1.2"}]}
        if i % 3 == 0:
            sent = "Deployed NLP chatbot model into production REST service."
            prefix_len = len(header) + 1 + sum(len(p) + 1 for p in parts)
            parts.append(sent)
            labels[i, APPLICATION] = 2
            gold["APPLICATION"] = {"level": 2, "spans": [{"start": prefix_len, "end": prefix_len + len(sent),
                                                          "section": "EXPERIENCE", "indicator": "APPLICATION.2.1"}]}
        body = " ".join(parts)
        text = f"{header}\n{body}"
        records.append({
            "id": f"cv-{i:03d}",
            "text": text,
            "languages": {"primary": "en"},
            "sections": [
                {"start": 0, "end": len(header), "label": "HEADER"},
                {"start": len(header) + 1, "end": len(text), "label": "EXPERIENCE"},
            ],
            "gold": gold,
        })
    return DevSet("toy", "sha", records, labels, np.array([f"g{i}" for i in range(n)]), np.array(["train"] * n))


def test_align_segmented_words_preserves_vietnamese_offsets():
    text = "Xây dựng mô hình học máy và làm sạch dữ liệu"
    segmented = "Xây_dựng mô_hình học_máy và làm_sạch dữ_liệu"
    aligned = branch_e.align_segmented_words(text, segmented)
    assert [(w, text[s:e]) for w, s, e in aligned] == [
        ("Xây_dựng", "Xây dựng"),
        ("mô_hình", "mô hình"),
        ("học_máy", "học máy"),
        ("và", "và"),
        ("làm_sạch", "làm sạch"),
        ("dữ_liệu", "dữ liệu"),
    ]


def test_bio_tokenize_and_decode_round_trip():
    dev = _toy_branch_e_dev(n=4)
    encoder = _tiny_bio_encoder(max_length=32)
    lex = tier0.Lexicon.load("data/dictionary/cv-lexicon-v1.yaml")
    rec = dev.records[0]  # has both DATA and APPLICATION spans
    wins = branch_e.tokenize_for_bio(rec, encoder, max_length=32, max_windows=4)
    # Build oracle probabilities directly from the gold BIO labels.
    oracle_probs = []
    for w in wins:
        p = np.zeros((len(w.input_ids), 3), dtype=np.float32)
        for i, lbl in enumerate(w.labels):
            p[i, lbl if lbl >= 0 else 0] = 1.0
        oracle_probs.append(p)
    decoded = branch_e.decode_bio_spans(rec, wins, oracle_probs, lex, prob_threshold=0.5, min_chars=8)
    gold_ints = branch_e.gold_intervals(rec)
    assert len(decoded) >= 1
    assert any(branch_e.span_iou((d.start, d.end), g) > 0.8 for d in decoded for g in gold_ints)


def test_qdrant_store_rest_protocol_and_memory_store_parity():
    fw = from_seed()
    inds = indicators.catalog(fw)[:5]
    rng = np.random.default_rng(7)
    embs = rng.normal(size=(5, 8)).astype(np.float32)
    embs /= np.linalg.norm(embs, axis=1, keepdims=True)

    mem = indicators.MemoryIndicatorStore()
    mem.upsert("cv-v1", inds, embs)
    mem_hits = mem.search("cv-v1", embs[2], top_k=3)
    assert mem_hits[0][0].code == inds[2].code and mem_hits[0][1] == pytest.approx(1.0, abs=1e-5)

    # Verify Qdrant REST calls using httpx.MockTransport.
    seen_requests: list[tuple[str, str]] = []
    stored_points: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((request.method, request.url.path))
        if request.method == "GET" and request.url.path.startswith("/collections/"):
            return httpx.Response(404)
        if request.method == "PUT" and request.url.path.endswith("/points"):
            payload = json.loads(request.content.decode())
            stored_points.extend(payload["points"])
            return httpx.Response(200, json={"status": "ok"})
        if request.method == "PUT":
            return httpx.Response(200, json={"status": "ok"})
        if request.method == "POST" and request.url.path.endswith("/points/search"):
            body = json.loads(request.content.decode())
            assert body["filter"]["must"][0]["match"]["value"] == "cv-v1"
            q = np.array(body["vector"], dtype=np.float32)
            scored = sorted(
                ((float(np.dot(q, np.array(pt["vector"]))), pt["payload"]) for pt in stored_points),
                key=lambda x: x[0], reverse=True,
            )[:body["limit"]]
            return httpx.Response(200, json={"result": [{"score": sc, "payload": pl} for sc, pl in scored]})
        return httpx.Response(500)

    client = httpx.Client(base_url="http://qdrant.test:6333", transport=httpx.MockTransport(handler))
    qstore = indicators.QdrantIndicatorStore("http://qdrant.test:6333", "bge-m3", client=client)
    qstore.upsert("cv-v1", inds, embs)
    q_hits = qstore.search("cv-v1", embs[2], top_k=3)
    assert [i.code for i, _ in q_hits] == [i.code for i, _ in mem_hits]
    assert ("PUT", "/collections/cv_indicators_cv_v1_bge_m3") in seen_requests
    assert ("PUT", "/collections/cv_indicators_cv_v1_bge_m3/points") in seen_requests
    assert ("POST", "/collections/cv_indicators_cv_v1_bge_m3/points/search") in seen_requests


def test_infer_levels_blocks_list_shortcut_and_ranks_missing_indicators():
    fw = from_seed()
    inds = indicators.catalog(fw)
    # Orthogonal synthetic embeddings so we control exact cosine similarity.
    data_1_2 = next(i for i, ind in enumerate(inds) if ind.code == "DATA.1.2")
    data_2_1 = next(i for i, ind in enumerate(inds) if ind.code == "DATA.2.1")
    embs = np.eye(len(inds), dtype=np.float32)
    store = indicators.MemoryIndicatorStore()
    store.upsert("cv-v1", inds, embs)

    # Weak list-only span ("Skills: SQL, Python") should be penalized below match_threshold.
    weak_span = indicators.CandidateSpan(0, 18, "Skills: SQL Python", "SKILLS", "rule", strong=False)
    weak_matches = indicators.match_spans([weak_span], embs[[data_1_2]], store, "cv-v1")
    assert weak_matches == []

    # Strong contextual span in EXPERIENCE satisfies DATA.1.2 -> level 1, and ranks level-2 indicators first as missing.
    strong_span = indicators.CandidateSpan(20, 75, "Cleaned missing and duplicate values in SQL dataset.", "EXPERIENCE", "both", strong=True)
    strong_matches = indicators.match_spans([strong_span], embs[[data_1_2]], store, "cv-v1")
    inferred = indicators.infer_levels(strong_matches, inds, [strong_span])
    assert inferred["DATA"]["level"] == 1
    assert len(inferred["DATA"]["spans"]) == 1
    missing_levels = [m["level"] for m in inferred["DATA"]["missing_indicators"]]
    assert missing_levels[:3] == [2, 2, 2]
    assert inferred["DATA"]["missing_indicators"][0]["distance"] == 1

    # Strong span matching DATA.2.1 reaches level 2.
    lvl2_span = indicators.CandidateSpan(80, 140, "Evaluated dataset quality criteria across pipelines.", "EXPERIENCE", "both", strong=True)
    m2 = indicators.match_spans([strong_span, lvl2_span], embs[[data_1_2, data_2_1]], store, "cv-v1")
    inf2 = indicators.infer_levels(m2, inds, [strong_span, lvl2_span])
    assert inf2["DATA"]["level"] == 2
    assert all(m["level"] == 3 for m in inf2["DATA"]["missing_indicators"])


def test_branch_e_end_to_end_and_review_scoring(tmp_path):
    dev = _toy_branch_e_dev(n=15)
    bio_enc = _tiny_bio_encoder(max_length=24)
    bi_enc = _tiny_bi_encoder()
    rr = _tiny_reranker()
    cfg = {
        "framework": {"seed": "data/frameworks/cv-v1.yaml"},
        "evaluation": {"folds": 3, "seeds": [11], "bootstrap": 20, "bootstrap_seed": 1,
                       "learnable_groups": ["DATA", "APPLICATION"], "reference": "tier0"},
        "tier0": {"lexicon": "data/dictionary/cv-lexicon-v1.yaml"},
        "branch_e": {
            "indicator_language": "bilingual",
            "include_weak_rule_spans": True,
            "expert_sample_size": 10,
            "threshold_quantiles": [0.4, 0.6],
            "bio": {
                "encoders": {"tiny-bio": {"max_length": 24, "segment": False}},
                "training": {"lr": 1e-3, "head_lr": 1e-2, "weight_decay": 0.0, "warmup": 0.0,
                             "epochs": 2, "patience": 2, "stop_folds": 3, "batch_windows": 8,
                             "max_windows": 4, "dropout": 0.0, "grad_clip": 1.0,
                             "max_class_weight": 4.0, "prob_threshold": 0.5, "min_span_chars": 8},
            },
            "bi_encoders": {"tiny-bi": {"pooling": "mean", "max_length": 32}},
            "rerankers": {"tiny-rr": {"max_length": 32}},
            "matching": {"top_k": 4, "rerank_top_k": 3, "match_threshold": 0.3,
                         "level_thresholds": {1: 0.3, 2: 0.5, 3: 0.7}},
            "primary_variant": "hybrid-tiny",
            "variants": {
                "rule-tiny": {"label": "Rule + tiny", "extractor": "rule", "bi_encoder": "tiny-bi", "reranker": None},
                "hybrid-tiny": {"label": "Hybrid + tiny", "extractor": "hybrid", "bio_encoder": "tiny-bio",
                                "bi_encoder": "tiny-bi", "reranker": "tiny-rr"},
            },
        },
    }
    run_dir = tmp_path / "run1"
    run_dir.mkdir()
    res = branch_e.run_branch_e(
        dev, cfg, run_dir=run_dir,
        bio_encoders={"tiny-bio": bio_enc},
        bi_encoders={"tiny-bi": bi_enc},
        rerankers={"tiny-rr": rr},
        device=torch.device("cpu"),
    )
    assert "hybrid-tiny" in res["variants"]
    assert (run_dir / "predictions.jsonl").is_file()
    assert (run_dir / "indicator-embeddings.npz").is_file()
    assert (run_dir / "evidence-review-worksheet.html").is_file()
    assert "tiny-bi" in res["indicator_retrieval"]

    # Score a mock expert review export and verify Wilson CI & Table 3.7 rendering.
    review_path = tmp_path / "review.json"
    review_path.write_text(json.dumps({
        "variant": "hybrid-tiny",
        "ratings": [{"verdict": "accept"}] * 8 + [{"verdict": "partial"}] * 1 + [{"verdict": "reject"}] * 1,
    }), encoding="utf-8")
    scored = branch_e.score_review(review_path)
    assert scored["rated"] == 10 and scored["strict_acceptance_rate"] == pytest.approx(0.8)
    assert scored["lenient_acceptance_rate"] == pytest.approx(0.9)
    res["expert_review"] = scored
    tbl = branch_e.table_3_7(res, "hybrid-tiny")
    assert "80.0%" in tbl and "Precision span" in tbl

    # Verify filter_spans drops single-word fragments and reuse_bio_from + supervised matcher works without retraining.
    frags = [
        indicators.CandidateSpan(0, 9, "analysts.", "SUMMARY", "bio"),
        indicators.CandidateSpan(0, 8, "Semantic", "SUMMARY", "bio"),
        indicators.CandidateSpan(0, 48, "Built data pipeline cleaning missing values.", "EXPERIENCE", "bio"),
    ]
    kept = indicators.filter_spans(frags, min_chars=20, min_words=3)
    assert [s.text for s in kept] == ["Built data pipeline cleaning missing values."]

    cfg_sup = json.loads(json.dumps(cfg))
    cfg_sup["branch_e"]["variants"]["hybrid-tiny-sup"] = {
        "label": "Hybrid + supervised", "extractor": "hybrid", "matcher": "supervised",
        "bio_encoder": "tiny-bio", "bi_encoder": "tiny-bi", "reranker": None,
    }
    cfg_sup["branch_e"]["primary_variant"] = "hybrid-tiny-sup"
    run_dir2 = tmp_path / "run2"
    run_dir2.mkdir()
    res2 = branch_e.run_branch_e(
        dev, cfg_sup, run_dir=run_dir2,
        bio_encoders=None,  # proves cached BIO folds are reused without even needing the BIO encoder!
        bi_encoders={"tiny-bi": bi_enc},
        rerankers={"tiny-rr": rr},
        reuse_bio_from=run_dir,
        device=torch.device("cpu"),
    )
    assert res2["bio_stats"]["tiny-bio"]["reused_from"] == run_dir.name
    assert "bi_plus_supervised_oof" in res2["indicator_retrieval"]["tiny-bi"]
    assert "hybrid-tiny-sup" in res2["variants"]


def _recorded_run(tmp_path):
    dev = _toy_branch_e_dev(n=18)
    evaluation = {"folds": 3, "seeds": [11, 23], "bootstrap": 20, "bootstrap_seed": 1,
                  "learnable_groups": ["DATA", "APPLICATION"], "reference": "tier0"}
    settings = {
        "framework": {"seed": "data/frameworks/cv-v1.yaml"}, "evaluation": evaluation,
        "tier0": {"lexicon": "data/dictionary/cv-lexicon-v1.yaml"},
        "branch_e": {
            "indicator_language": "bilingual", "include_weak_rule_spans": True, "expert_sample_size": 4,
            "threshold_quantiles": [0.4, 0.6],
            "bio": {"encoders": {"tiny-bio": {"max_length": 24, "segment": False}},
                    "training": {"lr": 1e-3, "head_lr": 1e-2, "weight_decay": 0.0, "warmup": 0.0, "epochs": 2, "patience": 2,
                                 "stop_folds": 3, "batch_windows": 8, "max_windows": 4, "dropout": 0.1, "grad_clip": 1.0,
                                 "max_class_weight": 4.0, "prob_threshold": 0.4, "min_span_chars": 8, "min_span_words": 2}},
            "bi_encoders": {"tiny-bi": {"pooling": "mean", "max_length": 32}},
            "matching": {"match_threshold": 0.3, "level_thresholds": {1: 0.3, 2: 0.5, 3: 0.7}},
            "primary_variant": "sup",
            "variants": {"sup": {"extractor": "hybrid", "matcher": "supervised", "bio_encoder": "tiny-bio",
                                 "bi_encoder": "tiny-bi", "reranker": None}},
        },
    }
    run = tmp_path / "phase7"
    run.mkdir()
    bi_encoder = _tiny_bi_encoder()
    result = branch_e.run_branch_e(dev, settings, run_dir=run, bio_encoders={"tiny-bio": _tiny_bio_encoder()},
                                   bi_encoders={"tiny-bi": bi_encoder}, device=torch.device("cpu"))
    (run / "results.json").write_text(json.dumps(result, default=float), encoding="utf-8")
    (run / "config.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    (run / "environment.json").write_text("{}", encoding="utf-8")
    config = {"evaluation": evaluation, "runs": {"branch_e": str(run)}, "branch_e": {"model": "sup"}}
    return dev, config, bi_encoder


def test_sensitivity_reproduces_the_recorded_run_and_predicts_only_rewritten_cvs(tmp_path):
    dev, config, bi_encoder = _recorded_run(tmp_path)
    emptied = [{**r, "text": "SUMMARY\nnothing", "sections": [{"start": 0, "end": 15, "label": "HEADER"}]} if i < 6 else r
               for i, r in enumerate(dev.records)]
    affected = {"emptied": sensitivity.changed(dev, emptied)}
    levels, agreement, _ = sensitivity.run_branch_e(dev, {"emptied": emptied}, affected, config, torch.device("cpu"),
                                                    _tiny_bio_encoder(), bi_encoder)
    assert agreement == 1.0
    assert levels["clean"].shape == (2, 18, 7) and levels["clean"][:, :6].any()
    assert not levels["emptied"][:, :6].any()
    assert np.array_equal(levels["emptied"][:, 6:], levels["clean"][:, 6:]) and levels["clean"][:, 6:].any()


def test_copies_and_silver_change_the_training_but_not_the_split(tmp_path, monkeypatch):
    dev, config, bi_encoder = _recorded_run(tmp_path)
    records = [{**r, "text": r["text"].replace("office", "ôffice"), "provenance": {"language": "vi" if i < 9 else "en"}}
               for i, r in enumerate(dev.records)]
    dev = DevSet("toy", "sha", records, dev.labels, dev.groups, dev.splits)
    copies = branch_e_silver.gold_copies(dev)
    assert sorted(copies) == list(range(9)) and copies[0]["gold"] == records[0]["gold"] and "ô" not in copies[0]["text"]
    documents = [{"id": f"s{i}", "text": r["text"], "sections": r["sections"], "language": "vi" if i % 2 else "en",
                  "levels": {g: r["gold"][g]["level"] for g in GROUPS},
                  "evidence": {g: v["spans"] for g, v in r["gold"].items() if v["spans"]}} for i, r in enumerate(records)]
    silver = branch_e_silver.silver_training(documents)
    assert len(silver) == 27 and silver[1]["id"] == silver[2]["id"] and "ô" not in silver[2]["text"]

    calls, original = [], branch_e.fine_tune_bio

    def spy(model, windows, fit, stop, *rest):
        calls.append((len(windows), set(fit.tolist()), set(stop.tolist())))
        return original(model, windows, fit, stop, *rest)
    monkeypatch.setattr(branch_e, "fine_tune_bio", spy)
    variants = {"no_diacritics": sensitivity.variant_records(records, "no_diacritics", 1)}
    affected = {"no_diacritics": sensitivity.changed(dev, variants["no_diacritics"])}
    levels, _, training = sensitivity.run_branch_e(
        dev, variants, affected, {**config, "pretraining": {"epochs": 1, "patience": 1}}, torch.device("cpu"),
        _tiny_bio_encoder(), bi_encoder, copies, silver)
    assert levels["no_diacritics"].shape == (2, 18, 7)
    assert [len(training["pretraining"]), len(training["folds"])] == [2, 6] and training["pretraining"][0]["epochs"] == 1
    ids = [s["id"] for s in silver]
    for size, fit, stop in calls:
        assert not fit & stop
        if size == 27 and len(fit | stop) == 27:
            assert not {ids[i] for i in fit} & {ids[i] for i in stop}
        else:
            assert all((i in fit) == (18 + i in fit) and (i in stop) == (18 + i in stop) for i in range(9))
