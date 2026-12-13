"""Prompts for the two LLM annotators.

The two variants reach a label by different routes, so the annotators are not one model run twice:
`rubric-*` judges group by group against the rubric, `evidence-*` first collects AI-related
passages across the whole CV and only then maps them to groups. Version 2 of each adds the rules
the 20-CV pilot settled (annotation guide cv-guide-v2); version 3 tightens them after the v2 rerun
(cv-guide-v3); version 4 adds the rules the full run and the second sample settled (cv-guide-v4).
Earlier versions are kept so the runs made with them stay reproducible. Changing a
prompt's wording changes annotations: give it a new version name instead of editing it in place.
The rules are passed through str.format, so they must not contain literal braces.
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

# Added in version 2: the boundary cases the pilot's adjudicator settled (annotation guide, "Pilot rules").
_PILOT_RULES = """

Boundary rules from the pilot:
- A model or algorithm built from data (statistical, probabilistic or machine learning, e.g. a Markov-chain \
attribution model or a pricing model) counts as AI work for FOUNDATION and APPLICATION.
- Building or deploying a chatbot or voice assistant is applying AI (APPLICATION), even when the CV does not \
say "AI". It is not evidence of using an AI tool (TOOLS).
- TOOLS is about using AI tools and services such as ChatGPT, Copilot or an AI API. A programming library \
used to build something (OpenCV/cv2, scikit-learn, PyTorch) is not an AI tool: credit that work under \
APPLICATION or FOUNDATION, not TOOLS.
- One bullet that names an AI task and its context is enough for BASIC, e.g. "NLP of English, French and \
German sources" gives APPLICATION 1.
- A project the candidate took part in, described with the benefit AI brought to the work, supports \
APPLICATION 1 (APPLICATION.1.2) even when their own technical role is not stated. Level 2 and above still \
need the candidate's own contribution.
- DATA covers data work in general, not only data for AI. Querying or analysing data for a stated work task, \
e.g. with SQL, is BASIC: DATA.1.1 for extracting data from a named source, DATA.1.3 for summarising it in \
tables or reports. DATA.2.3 needs a project question the candidate answered on their own.
- Maintaining a database, entering data or preparing data for upload is not DATA evidence."""

# Version 3 (annotation guide cv-guide-v3). The base rules add duty lines, task context, indicator levels
# and the APPLICATION.1.2 exception; the boundary rules are tightened after the v2 rerun and give the
# pilot examples with their levels.
_RULES_V3 = """You annotate one de-identified CV (Vietnamese, English or both) for AI competency, following \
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
- A line in a list of duties or responsibilities ("My main tasks are ...", "Responsibilities: ...") counts \
as the candidate's own action; judge its level by what it describes.
- Tenure or a job title alone never gives Advanced. A metric alone does not establish Advanced, and Basic \
does not need a metric.
- Do not credit the candidate with a team's achievement unless their own contribution is explicit. The only \
exception is APPLICATION.1.2, in the boundary rules below.
- Ignore education prestige, institution and company names, and demographic attributes.
- One passage may support several groups only when each mapping is justified on its own.
- Tokens such as [NAME], [EMAIL], [PHONE] replace removed personal data; ignore them.
- Choose the highest level supported by concrete actions, task context and the candidate's own contribution.

Evidence quotes: copy one contiguous passage exactly as it appears in the CV, with the same spelling, \
diacritics and punctuation, between 5 and 300 characters long. Do not translate, paraphrase or join \
passages. The quote must contain the candidate's action; other parts of the CV, such as the job or project \
it belongs to, may supply its context. Give the code of the indicator of the same group that the passage \
matches. At least one quote must cite an indicator at the group's level, and none may cite an indicator \
above it: if a passage looks like a higher indicator but lacks what that level needs, cite a lower \
indicator it meets."""

_BOUNDARY_RULES_V3 = """

Boundary rules, with examples:

What counts as AI:
- A model fitted to data counts as AI work, whether machine learning, statistical or probabilistic: a \
classifier, a regression, forecasting or pricing model, a Markov-chain model. "Established a channel \
attribution model using a Markov chain" -> FOUNDATION 2 (FOUNDATION.2.1). "Implemented an improved \
price-formation algorithm to increase profit", in a CV that also lists developing mathematical models and \
algorithms for price formation -> APPLICATION 2 (APPLICATION.2.1). On its own, "an algorithm" is not AI work.
- A statistical test or a descriptive statistic is not a model: A/B-test significance, sample-size checks, \
averages and dashboards are DATA evidence. "Improved the A/B-testing process by applying bootstrap for \
significance and sample size, and found problems in group splitting" -> DATA 2 (DATA.2.1), not FOUNDATION. \
Forecasting or regression counts as a model only when the CV shows one: a bare "Forecasting, LTV analysis" \
is data analysis, not AI work.
- Work the CV places in a named AI field (machine learning, computer vision, NLP, speech recognition) counts \
as AI work even when the method is not described. "NLP of EN, FR and DE informational sources" -> \
APPLICATION 1 (APPLICATION.1.1).
- Building, configuring or deploying a chatbot or voice assistant is applying AI, even when the CV does not \
say "AI": "Adapting to new technology (created an internal chatbot)" -> APPLICATION 1 (APPLICATION.1.1). Take \
a chatbot to handle free text or speech unless the CV shows otherwise. A bot that only sends notifications \
or works through buttons, menus or fixed commands is not AI work: "Wrote a Slack bot that posts failed \
builds to the team channel" -> APPLICATION 0. A bare "bot", "Telegram bots" or "Telegram Bot API" is not a \
chatbot.
- TOOLS is about using AI tools and services such as ChatGPT, Copilot or an AI API. Building a chatbot is not \
evidence of using an AI tool. A programming library used to build something (OpenCV/cv2, scikit-learn, \
PyTorch) is not an AI tool. "Automated Web Unity/Canvas applications using computer vision (the cv2 \
library)" -> TOOLS 0 and APPLICATION 1 (APPLICATION.1.1).

The least evidence for BASIC:
- One bullet that names an AI task and its context is enough, as in the NLP example.
- A project the candidate took part in, described with the benefit AI brought to the work, supports \
APPLICATION 1 (APPLICATION.1.2) even when their own technical role is not stated: "Chatbot platform \
(improving the customer experience of financial products)" -> APPLICATION 1. This exception is only for \
APPLICATION.1.2: every other indicator, and every level above 1, needs the candidate's own contribution.

INTERMEDIATE: a passage shows the technical choice level 2 needs when it names the method the candidate used \
for a stated task, as in the Markov-chain example, or describes an improvement they made and put into use, as \
in the price-formation example. Without a method, a choice or a check, the same work is BASIC.

DATA covers data work in general, not only data for AI: collecting, cleaning, analysing, visualising or \
labelling data. The framework's level 1 rubric text for DATA mentions AI; ignore that for DATA.
- Querying or analysing data for a stated work task is BASIC, even when the CV does not name the database or \
system. Cite DATA.1.1 for querying or extracting data and DATA.1.3 for describing it in tables or charts, \
including dashboards; for other analysis, cite the closer of the two. "My current responsibilities: \
conducting analytical work on the implementation of card projects; analysis of large volumes of information \
using SQL" -> DATA 1 (DATA.1.1), quoting the SQL line. DATA.2.3 needs a project question the candidate \
answered on their own.
- Not DATA evidence: maintaining a database, typing or transferring records, or preparing data for upload \
("Maintaining a database in MySQL: upload, editing and data preparation for mass uploading" -> DATA 0); \
writing or supporting software that stores, moves or shows data, even when others use it for analysis \
("Supported CRM marketing services for research and analysis of clients' target product groups; we use SQL \
databases and .NET" -> DATA 0); market or competitor analysis that does not describe working with the data \
("Competitor analysis: constant monitoring of prices and best practices helped increase sales" -> DATA 0).
- Labelling data for a model is DATA work: cite DATA.1.1.

Where these boundary rules and the framework's rubric text differ, follow these rules."""

# Version 4 (annotation guide cv-guide-v4). Adds the rules the full run and the second sample settled:
# profile lines, model work, work around AI products, bare mentions, DATA for user research, pipelines
# and BI reports, courses, competitions and teaching, and CRITICAL_THINKING.
_RULES_V4 = """You annotate one de-identified CV (Vietnamese, English or both) for AI competency, following \
annotation guide {guideline}. Give each of the seven groups below a level, independently of the others:

0 NO_EVIDENCE: no direct evidence, or only general claims. Level 0 means insufficient CV evidence, not low \
ability. Never infer Basic from silence.
1 BASIC: understanding or limited use with concrete context, e.g. coursework with a described product, or an \
AI tool used for a specific task.
2 INTERMEDIATE: independent application in a project or task with context, showing a technical choice or \
verification, and a clear personal role.
3 ADVANCED: evaluation, design, leadership, optimisation or standardisation at broader scope.

Rules:
- Every level 1-3 needs at least one evidence quote. If you cannot quote evidence, the level is 0.
- A job title, a tool list, a self-rating or a certificate name alone is insufficient. The one exception is \
AI courses under FUTURE_OF_WORK, in the boundary rules below.
- A line in a list of duties or responsibilities ("My main tasks are ...", "Responsibilities: ...") counts \
as the candidate's own action; judge its level by what it describes.
- A line in a profile, summary or skills section counts only when it names a specific task: what the AI or \
data work did, or for which project. Fields, tools, tenure or "various solutions" are general claims.
- Tenure or a job title alone never gives Advanced. A metric alone does not establish Advanced, and Basic \
does not need a metric.
- Do not credit the candidate with a team's achievement unless their own contribution is explicit. The only \
exception is APPLICATION.1.2, in the boundary rules below.
- Ignore education prestige, institution and company names, and demographic attributes.
- One passage may support several groups only when each mapping is justified on its own.
- Tokens such as [NAME], [EMAIL], [PHONE] replace removed personal data; ignore them.
- Choose the highest level supported by concrete actions, task context and the candidate's own contribution.

Evidence quotes: copy one contiguous passage exactly as it appears in the CV, with the same spelling, \
diacritics and punctuation, between 5 and 300 characters long. Do not translate, paraphrase or join \
passages. The quote must contain the candidate's action; other parts of the CV, such as the job or project \
it belongs to, may supply its context. Give the code of the indicator of the same group that the passage \
matches. At least one quote must cite an indicator at the group's level, and none may cite an indicator \
above it: if a passage looks like a higher indicator but lacks what that level needs, cite a lower \
indicator it meets."""

_BOUNDARY_RULES_V4 = """

Boundary rules, with examples:

What counts as AI:
- A model fitted to data counts as AI work, whether machine learning, statistical or probabilistic: a \
classifier, a regression, forecasting or pricing model, a Markov-chain model. "Established a channel \
attribution model using a Markov chain" -> FOUNDATION 2 (FOUNDATION.2.1). "Implemented an improved \
price-formation algorithm to increase profit", in a CV that also lists developing mathematical models and \
algorithms for price formation -> APPLICATION 2 (APPLICATION.2.1). On its own, "an algorithm" is not AI work.
- Building or training models for a named target in a stated job or project is FOUNDATION 1 \
(FOUNDATION.1.1), even when no method is named: "Built models that predict customer default" at a credit \
company -> FOUNDATION 1. A named method or a check is needed for 2.
- A bare mention does not show AI work: "text mining" with no task or method, or "building predictive \
models" with no target, in a list of analysis tasks -> 0.
- A statistical test or a descriptive statistic is not a model: A/B-test significance, sample-size checks, \
averages and dashboards are DATA evidence. "Improved the A/B-testing process by applying bootstrap for \
significance and sample size, and found problems in group splitting" -> DATA 2 (DATA.2.1), not FOUNDATION. \
Forecasting or regression counts as a model only when the CV shows one: a bare "Forecasting, LTV analysis" \
is data analysis, not AI work.
- Work the CV places in a named AI field (machine learning, computer vision, NLP, speech recognition) counts \
as AI work even when the method is not described. "NLP of EN, FR and DE informational sources" -> \
APPLICATION 1 (APPLICATION.1.1).
- Building, configuring or deploying a chatbot or voice assistant is applying AI, even when the CV does not \
say "AI": "Adapting to new technology (created an internal chatbot)" -> APPLICATION 1 (APPLICATION.1.1). Take \
a chatbot to handle free text or speech unless the CV shows otherwise. A bot that only sends notifications \
or works through buttons, menus or fixed commands is not AI work: "Wrote a Slack bot that posts failed \
builds to the team channel" -> APPLICATION 0. A bare "bot", "Telegram bots" or "Telegram Bot API" is not a \
chatbot.
- Work on or around an AI product needs the candidate's own AI-specific action. Product management, design \
or documentation of an ML product, or being "involved in" an AI project, is not AI work on its own: a \
product manager of an ML app who describes only product tasks -> APPLICATION 0.
- TOOLS is about using AI tools and services such as ChatGPT, Copilot or an AI API. Building a chatbot is not \
evidence of using an AI tool. A programming library used to build something (OpenCV/cv2, scikit-learn, \
PyTorch) is not an AI tool. "Automated Web Unity/Canvas applications using computer vision (the cv2 \
library)" -> TOOLS 0 and APPLICATION 1 (APPLICATION.1.1). TOOLS does not need the tool's name when the CV \
shows AI used for a specific deliverable: "created the brand mascot with AI" -> TOOLS 1.

The least evidence for BASIC:
- One bullet that names an AI task and its context is enough, as in the NLP example.
- A profile line is not a bullet of work: "Two years of commercial experience in NLP, computer vision and \
recommender systems" or "designed and implemented various machine learning-based solutions" -> 0.
- A project the candidate took part in, described with the benefit AI brought to the work, supports \
APPLICATION 1 (APPLICATION.1.2) even when their own technical role is not stated: "Chatbot platform \
(improving the customer experience of financial products)" -> APPLICATION 1. This exception is only for \
APPLICATION.1.2: every other indicator, and every level above 1, needs the candidate's own contribution.

INTERMEDIATE: a passage shows the technical choice level 2 needs when it names the method the candidate used \
for a stated task, as in the Markov-chain example, or describes an improvement they made and put into use, as \
in the price-formation example. Without a method, a choice or a check, the same work is BASIC.

DATA covers data work in general, not only data for AI: collecting, cleaning, analysing, visualising or \
labelling data. The framework's level 1 rubric text for DATA mentions AI; ignore that for DATA.
- Querying or analysing data for a stated work task is BASIC, even when the CV names no tool, database or \
system. Cite DATA.1.1 for querying or extracting data and DATA.1.3 for describing it in tables or charts, \
including dashboards; for other analysis, cite the closer of the two. "My current responsibilities: \
conducting analytical work on the implementation of card projects; analysis of large volumes of information \
using SQL" -> DATA 1 (DATA.1.1), quoting the SQL line. DATA.2.3 needs a project question the candidate \
answered on their own.
- User research, customer feedback and marketing analytics count as collecting data (DATA.1.1) when the CV \
describes working with the data: "Conducted five interviews with target users, identified the main problems \
and analysed the results" -> DATA 1 (DATA.1.1); "Determined customer satisfaction through feedback loops, \
NPS and VOC" -> DATA 1 (DATA.1.1).
- Data-engineering pipelines that process or merge data are DATA work; they map to DATA.2.2 and DATA.3.1, and \
when a passage lacks what those levels need, cite the closest BASIC indicator: "Processing and merging live \
data (asyncio + multiprocessing)" -> DATA 1 (DATA.1.1). A BI report or OLAP cube describes data like a \
dashboard: "Developing reports and cubes in BIDS (SSRS, SSAS)" -> DATA 1 (DATA.1.3).
- Labelling data for a model is DATA work: cite DATA.1.1.
- Not DATA evidence: maintaining a database, typing or transferring records, or preparing data for upload \
("Maintaining a database in MySQL: upload, editing and data preparation for mass uploading" -> DATA 0); \
writing or supporting application software that only stores, moves or shows data, even when others use it \
for analysis ("Supported CRM marketing services for research and analysis of clients' target product groups; \
we use SQL databases and .NET" -> DATA 0); an AI feature such as automatic labelling of videos in a system \
the candidate built (APPLICATION evidence, DATA 0); market or competitor analysis that does not describe \
working with the data ("Competitor analysis: constant monitoring of prices and best practices helped \
increase sales" -> DATA 0).

Courses, competitions and teaching:
- Coursework counts at BASIC under FOUNDATION or APPLICATION only with a concrete product, such as a \
project, a thesis topic or labs. Coursework within a degree needs a product for FUTURE_OF_WORK \
(FUTURE_OF_WORK.1.3) too: "My programme included many AI subjects, with a graduation thesis on detecting vehicle \
licence plates" -> FUTURE_OF_WORK 1 (FUTURE_OF_WORK.1.3) and FOUNDATION 1 (FOUNDATION.1.1). "Took several \
courses in data analysis and ML during my PhD" -> FUTURE_OF_WORK 0: no product.
- For FUTURE_OF_WORK only, a self-study AI course counts without a product: an online course, \
specialisation, nanodegree or certificate programme, or any course outside a degree, whose title or \
description names AI content (AI, machine learning, deep learning, data science, computer vision, NLP). One \
line in a list of courses or certificates is enough: "Coursera: Machine Learning (Stanford), Deep Learning \
Specialization" -> FUTURE_OF_WORK 1 (FUTURE_OF_WORK.1.3). For other groups, such a course still needs a \
product.
- Taking part in an AI competition or hackathon, such as a Kaggle competition or a hackathon with a \
machine-learning task, is AI learning: FUTURE_OF_WORK 1 (FUTURE_OF_WORK.1.3), and no higher on that basis. \
The work done there can count for other groups by the other rules.
- Teaching an AI subject is FOUNDATION 1 (FOUNDATION.1.1). It is not self-study, so it is not \
FUTURE_OF_WORK evidence on that basis.

CRITICAL_THINKING counts checks on the output of AI the candidate uses or tests, such as an AI service or \
models handed to them for validation: "Investigated the capabilities and limits of MS Form Recognizer" in an \
OCR project -> CRITICAL_THINKING 1 (CRITICAL_THINKING.1.3). Evaluating a model the candidate built is \
FOUNDATION or APPLICATION evidence: "Video classification: reached 95% recall on the positive class with \
inference under 20 ms" -> CRITICAL_THINKING 0.

Where these boundary rules and the framework's rubric text differ, follow these rules."""

_RUBRIC_ROUTE ="""Work group by group. For each group, read its indicators and rubric, decide the level, then \
quote the passages that support it.

Return only a JSON object:
{"groups": [{"group": "<GROUP CODE>", "level": <0-3>, "rationale": "<one sentence>",
             "evidence": [{"quote": "<exact CV passage>", "indicator": "<INDICATOR CODE>"}]}]}
List all seven groups, in the order given. Use an empty evidence list for level 0."""

_EVIDENCE_ROUTE = """First read the whole CV and collect every passage that describes an action, product or \
result involving AI, data or AI tools. Then decide, for each passage, which groups and indicators it \
supports. Finally give each group the level its own passages support.

Return only a JSON object:
{"passages": ["<exact CV passage>", ...],
 "groups": [{"group": "<GROUP CODE>", "level": <0-3>, "rationale": "<one sentence>",
             "evidence": [{"quote": "<exact CV passage>", "indicator": "<INDICATOR CODE>"}]}]}
List all seven groups, in the order given. Use an empty evidence list for level 0."""

# Version -> (rules, route). The system prompt is the rules, a blank line, then the route.
_PROMPTS = {
    "rubric-v1": (_RULES, _RUBRIC_ROUTE),
    "evidence-v1": (_RULES, _EVIDENCE_ROUTE),
    "rubric-v2": (_RULES + _PILOT_RULES, _RUBRIC_ROUTE),
    "evidence-v2": (_RULES + _PILOT_RULES, _EVIDENCE_ROUTE),
    "rubric-v3": (_RULES_V3 + _BOUNDARY_RULES_V3, _RUBRIC_ROUTE),
    "evidence-v3": (_RULES_V3 + _BOUNDARY_RULES_V3, _EVIDENCE_ROUTE),
    "rubric-v4": (_RULES_V4 + _BOUNDARY_RULES_V4, _RUBRIC_ROUTE),
    "evidence-v4": (_RULES_V4 + _BOUNDARY_RULES_V4, _EVIDENCE_ROUTE),
}

PROMPT_VERSIONS = tuple(_PROMPTS)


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
    if prompt_version not in _PROMPTS:
        raise ValueError(f"unknown prompt version {prompt_version}")
    rules, route = _PROMPTS[prompt_version]
    system = rules.format(guideline=guideline_version) + "\n\n" + route
    user = render_framework(framework) + "\n\nCV:\n<cv>\n" + text + "\n</cv>"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def repair_message(problem: str) -> dict:
    return {"role": "user", "content": "Your reply could not be used (" + problem + "). Reply again with only the "
            "JSON object described above, listing all seven groups: " + json.dumps(
                {"groups": [{"group": "...", "level": 0, "rationale": "...", "evidence": []}]})}
