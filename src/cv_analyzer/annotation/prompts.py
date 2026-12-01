"""Prompts for the two LLM annotators.

The two variants reach a label by different routes, so the annotators are not one model run twice:
`rubric-v1` judges group by group against the rubric, `evidence-v1` first collects AI-related
passages across the whole CV and only then maps them to groups. Changing a prompt's wording changes
annotations: give it a new version name instead of editing it in place.
"""
import json

LEVELS = {0: "NO_EVIDENCE", 1: "BASIC", 2: "INTERMEDIATE", 3: "ADVANCED"}

_RULES = """You annotate one de-identified CV (Vietnamese, English or both) for AI competency, following \
annotation guide {guideline}. Give each of the seven groups below a level, independently of the others:

0 NO_EVIDENCE: no direct evidence, or only general claims. Level 0 means insufficient CV evidence, not low \
ability. Never infer Basic from silence.
1 BASIC: understanding or limited use with concrete context, e.g. coursework or a certificate with a \
described product, or an AI tool used for a specific task.
2 INTERMEDIATE: independent application in a project or task with context, showing a technical choice or \
verification, and a clear personal role.
3 ADVANCED: evaluation, design, leadership, optimisation or standardisation at broader scope.

Rules:
- Every level 1-3 needs at least one evidence quote. If you cannot quote evidence, the level is 0.
- A job title, a tool list, a self-rating or a certificate name alone is insufficient.
- Tenure or a job title alone never gives Advanced. A metric alone does not establish Advanced.
- Do not credit the candidate with a team's achievement unless their own contribution is explicit.
- Ignore education prestige, institution and company names, and demographic attributes.
- One passage may support several groups only when each mapping is justified on its own.
- Tokens such as [NAME], [EMAIL], [PHONE] replace removed personal data; ignore them.
- Choose the highest level supported by concrete actions, task context and the candidate's own contribution.

Evidence quotes: copy one contiguous passage exactly as it appears in the CV, with the same spelling, \
diacritics and punctuation, between 5 and 300 characters long. Do not translate, paraphrase or join \
passages. Give the code of the indicator of the same group that the passage matches."""

_ROUTES = {
    "rubric-v1": """Work group by group. For each group, read its indicators and rubric, decide the level, then \
quote the passages that support it.

Return only a JSON object:
{"groups": [{"group": "<GROUP CODE>", "level": <0-3>, "rationale": "<one sentence>",
             "evidence": [{"quote": "<exact CV passage>", "indicator": "<INDICATOR CODE>"}]}]}
List all seven groups, in the order given. Use an empty evidence list for level 0.""",
    "evidence-v1": """First read the whole CV and collect every passage that describes an action, product or \
result involving AI, data or AI tools. Then decide, for each passage, which groups and indicators it \
supports. Finally give each group the level its own passages support.

Return only a JSON object:
{"passages": ["<exact CV passage>", ...],
 "groups": [{"group": "<GROUP CODE>", "level": <0-3>, "rationale": "<one sentence>",
             "evidence": [{"quote": "<exact CV passage>", "indicator": "<INDICATOR CODE>"}]}]}
List all seven groups, in the order given. Use an empty evidence list for level 0.""",
}

PROMPT_VERSIONS = tuple(_ROUTES)


def render_framework(framework: dict) -> str:
    lines = [f"Framework {framework['version']}:"]
    for group in framework["groups"]:
        lines.append(f"\n## {group['code']}: {group['name_en']} / {group['name_vi']}")
        lines.append("Indicators:")
        for indicator in sorted(group["indicators"], key=lambda i: (i["level"], i["code"])):
            lines.append(f"- {indicator['code']} (level {indicator['level']}): {indicator['text_en']} / "
                         f"{indicator['text_vi']}")
        rubric = sorted(group.get("rubric", []), key=lambda r: r["level"])
        if rubric:
            lines.append("Rubric:")
        for rule in rubric:
            lines.append(f"- Level {rule['level']} {LEVELS[rule['level']]}. Accepted: {rule['accepted_evidence']} "
                         f"Insufficient: {rule['insufficient_evidence']} Example: {rule['example']}")
    return "\n".join(lines)


def messages(prompt_version: str, guideline_version: str, framework: dict, text: str) -> list[dict]:
    if prompt_version not in _ROUTES:
        raise ValueError(f"unknown prompt version {prompt_version}")
    system = _RULES.format(guideline=guideline_version) + "\n\n" + _ROUTES[prompt_version]
    user = render_framework(framework) + "\n\nCV:\n<cv>\n" + text + "\n</cv>"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def repair_message(problem: str) -> dict:
    return {"role": "user", "content": "Your reply could not be used (" + problem + "). Reply again with only the "
            "JSON object described above, listing all seven groups: " + json.dumps(
                {"groups": [{"group": "...", "level": 0, "rationale": "...", "evidence": []}]})}
