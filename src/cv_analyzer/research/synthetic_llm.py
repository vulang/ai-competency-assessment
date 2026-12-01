"""Source D: synthetic CVs written by an LLM for target levels per group (thesis §2.4.1).

Each CV follows a scenario: a target level 0–3 for each of the seven groups, a language and a
profile. Scenarios cycle a "focus" group through levels 1–3, so every group × level cell gets
examples, and sample the other groups mostly at 0–1. The LLM writes the CV as JSON sections, which
are rendered to DOCX with an invented name and contacts, so the CV goes through the same
preprocessing and de-identification as real uploads.

Synthetic CVs are for training and balancing only: the API marks source D as synthetic, and the split
builder never places them in validation or test. Their scenario is a design target, not a label;
they are annotated like any other CV.

Configure the endpoint like the annotators: CV_SYNTH_BASE_URL / CV_SYNTH_MODEL / CV_SYNTH_API_KEY,
falling back to CV_LLM_*.

Usage:
  python -m cv_analyzer.research.synthetic_llm --out DIR [--count 70] [--seed 11]
         [--upload http://localhost:5000 --token TOKEN]
"""
import argparse
import hashlib
import io
import json
import os
import random
from pathlib import Path

import httpx

from ..annotation.framework import from_seed
from ..annotation.llm import AnnotatorProfile, LlmUnavailable, complete
from .dataset import GROUPS

PROMPT_VERSION = "synth-v1"
PROFILES = ["sinh viên năm cuối ngành Khoa học máy tính", "kỹ sư phần mềm 2 năm kinh nghiệm",
            "chuyên viên phân tích dữ liệu", "sinh viên Kỹ thuật phần mềm đang thực tập",
            "cựu sinh viên Hệ thống thông tin làm kiểm thử", "kỹ sư DevOps", "nhà phát triển front-end"]
LANGUAGES = ["vi", "vi", "en", "mixed"]
GIVEN = ["Lâm", "Khuê", "Tùng", "Nhi", "Phong", "Diệp", "Quỳnh", "Thắng"]
SURNAMES = ["Đinh", "Tạ", "La", "Mạc", "Quách", "Lưu"]


def scenarios(count: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    result = []
    for index in range(count):
        focus = GROUPS[index % len(GROUPS)]
        levels = {g: rng.choices([0, 1, 2], weights=[5, 3, 1])[0] for g in GROUPS}
        levels[focus] = index // len(GROUPS) % 3 + 1
        result.append({"index": index, "focus": focus, "levels": levels, "language": rng.choice(LANGUAGES),
                       "profile": rng.choice(PROFILES)})
    return result


def messages(scenario: dict, framework: dict) -> list[dict]:
    rubric = []
    for group in framework["groups"]:
        level = scenario["levels"][group["code"]]
        rules = {r["level"]: r for r in group["rubric"]}
        rule = rules.get(level)
        rubric.append(f"- {group['code']} ({group['name_en']}): target level {level}. "
                      + (f"Evidence must meet: {rule['accepted_evidence']} Avoid: {rule['insufficient_evidence']}"
                         if rule else ""))
    language = {"vi": "Vietnamese", "en": "English", "mixed": "Vietnamese with some English sections and terms"}
    system = ("You write realistic but entirely fictional CVs of Vietnamese IT students and graduates, for training "
              "a classifier. Never use real people, real contact details or real employers' internal facts.")
    user = (f"Write a CV for a {scenario['profile']} in {language[scenario['language']]}.\n"
            "For each competency group below, the CV must contain evidence that supports exactly the target level "
            "under the rubric, no more and no less. For level 0, the CV may list related tools but must not describe "
            "any action, product or result for that group. Vary wording; do not name the levels or groups.\n"
            + "\n".join(rubric)
            + "\n\nReturn only JSON: {\"sections\": [{\"heading\": \"...\", \"lines\": [\"...\"]}]} with 4-7 sections "
              "such as summary, education, experience, projects, skills, certifications. Do not include a name or "
              "contact details.")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def render(sections: list[dict], rng: random.Random) -> bytes:
    from docx import Document
    document = Document()
    document.core_properties.author = ""
    name = f"{rng.choice(SURNAMES)} {rng.choice(['Văn', 'Thị', 'Minh', 'Gia'])} {rng.choice(GIVEN)}"
    document.add_paragraph(name).runs[0].bold = True
    document.add_paragraph(f"Email: synthetic{rng.randrange(10_000)}@example.org | "
                           f"SĐT: 09{rng.randrange(10**7, 10**8)}")
    for section in sections:
        document.add_paragraph(str(section.get("heading", ""))).runs[0].bold = True
        for line in section.get("lines") or []:
            document.add_paragraph(str(line))
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def generate(scenario: dict, framework: dict, profile: AnnotatorProfile, seed: int, complete_fn=complete) -> tuple[bytes, dict]:
    reply, usage = complete_fn(profile, messages(scenario, framework))
    data = json.loads(reply.strip().removeprefix("```json").removesuffix("```"))
    sections = data["sections"] if isinstance(data, dict) else None
    if not isinstance(sections, list) or not sections:
        raise ValueError("no sections")
    content = render(sections, random.Random(f"{seed}:{scenario['index']}"))
    provenance = {"generator": "synthetic_llm", "prompt_version": PROMPT_VERSION, "model": profile.model,
                  "endpoint_host": profile.public()["endpoint_host"], "seed": seed, "framework_version": framework["version"],
                  "scenario": scenario, "reply_sha256": hashlib.sha256(reply.encode()).hexdigest(),
                  "usage": {k: v for k, v in usage.items() if isinstance(v, int)}}
    return content, provenance


def profile_from_env(env=None) -> AnnotatorProfile:
    env = os.environ if env is None else env

    def get(key, default=None):
        return env.get(f"CV_SYNTH_{key}") or env.get(f"CV_LLM_{key}") or default
    if not get("MODEL"):
        raise SystemExit("Set CV_SYNTH_MODEL or CV_LLM_MODEL (and BASE_URL / API_KEY) for the generator.")
    return AnnotatorProfile(name="synth", base_url=get("BASE_URL", "https://api.openai.com/v1").rstrip("/"),
                            model=get("MODEL"), api_key=get("API_KEY", ""), prompt_version=PROMPT_VERSION,
                            temperature=float(get("TEMPERATURE", "0.9")), seed=None)


def upload(base_url: str, token: str, name: str, content: bytes, provenance: dict, source: str = "D") -> str:
    response = httpx.post(f"{base_url.rstrip('/')}/api/admin/cv/import", headers={"Authorization": f"Bearer {token}"},
                          data={"source": source, "provenance": json.dumps(provenance, ensure_ascii=False)},
                          files={"file": (name, content, "application/vnd.openxmlformats-officedocument."
                                                         "wordprocessingml.document")}, timeout=60)
    response.raise_for_status()
    return response.json()["id"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, default=70)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--upload", help="API base URL; imports each CV as source D")
    parser.add_argument("--token", help="admin access token for --upload")
    args = parser.parse_args()
    profile = profile_from_env()
    framework = from_seed()
    args.out.mkdir(parents=True, exist_ok=True)
    with open(args.out / "provenance.jsonl", "a", encoding="utf-8") as log:
        for scenario in scenarios(args.count, args.seed):
            name = f"synthetic-{args.seed}-{scenario['index']:03d}.docx"
            if (args.out / name).exists():
                continue
            try:
                content, provenance = generate(scenario, framework, profile, args.seed)
            except (LlmUnavailable, ValueError, KeyError, json.JSONDecodeError) as exc:
                print(f"{name}: skipped ({type(exc).__name__})")
                continue
            (args.out / name).write_bytes(content)
            record = {"file": name, **provenance}
            if args.upload:
                record["document_id"] = upload(args.upload, args.token or "", name, content, provenance)
            log.write(json.dumps(record, ensure_ascii=False) + "\n")
            print(f"{name}: focus {scenario['focus']}={scenario['levels'][scenario['focus']]}")


if __name__ == "__main__":
    main()
