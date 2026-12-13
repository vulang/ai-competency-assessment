# CV annotation guide — v4

Status: expert review and approval of v1 confirmed by the project owner on 2026-10-12.
v2 (`cv-guide-v2`) added the [pilot rules](#pilot-rules), confirmed by the project owner on
2026-12-05 after the 20-CV pilot. v3 (`cv-guide-v3`), drafted on 2026-12-06 after the v2 rerun,
tightens those rules and adds rules for the cases the rerun left open; the project owner has not
yet confirmed it. Agreement outside the pilot has been measured under v3 on the 254 Ready CVs not
in it: Krippendorff's α 0.82 (95% CI 0.77–0.86) between the two LLM annotators. v4
(`cv-guide-v4`, 2026-12-13) adds the rules the project owner confirmed after the full run and the
second sample, and writes down the readings of v3 that the full run's decisions used (see
[Rules from the full run and the second sample](#rules-from-the-full-run-and-the-second-sample)).
v4 keeps every rule of v3, and the project owner confirmed it as final on 2026-12-13.
The expert has not reviewed any rule added since v1. [Versions](#versions) lists what changed.

Framework: `cv-v1`, in [the published framework seed](../data/frameworks/cv-v1.yaml).
The seed uses JSON syntax, a subset of YAML 1.2, and is embedded directly in the
API assembly. It contains proposed indicators derived from the existing catalogue
and aligned to thesis v8.1 §1.2 and §2.3. The thesis lists Appendices A and B as
planned, without their full indicator set or annotation handbook. The expert's name
and review date were not supplied. Where this guide and the seed's rubric text differ,
this guide applies; [The scope of DATA](#the-scope-of-data) describes the one known case.

## Labels and evidence

Annotate each of the seven groups independently. Use 0 (`NO_EVIDENCE`), 1 (`BASIC`),
2 (`INTERMEDIATE`), or 3 (`ADVANCED`). Level 0 means insufficient CV evidence;
it does not mean the candidate has no ability. Do not convert a test score into a CV label.

For every label 1–3, record at least one exact span from the preprocessed CV,
its section, start/end offsets, and the matching indicator code. Offsets use
half-open intervals in the stored normalized text; never calculate them on the raw
PDF or a differently normalized copy. Record the framework, guide and preprocessing versions.

- The span must contain the candidate's action. Other parts of the CV, such as the job or
  project it belongs to, may supply its task context.
- At least one span must cite an indicator at the label's level, and none may cite an
  indicator above it; other spans may cite lower indicators of the same group. When a passage
  looks like a higher indicator but lacks what that level needs, such as the candidate's own
  role, cite a lower indicator it does meet.

A job title, tool list, self rating, or certificate name alone is insufficient; the one
exception is an AI course under FUTURE_OF_WORK (see
[Courses, competitions and teaching](#courses-competitions-and-teaching)). A line in a
list of duties or responsibilities (“My main tasks are …”, “Responsibilities: …”) counts as
the candidate's own action; judge its level by what it describes. A line in a profile, summary
or skills section counts only when it names a specific task (see
[Readings of v3](#readings-of-v3)). Coursework or a certificate
can support Basic when a concrete product and context are described. Intermediate requires independent application with a technical choice or verification
and a clear personal role; see
[what counts as a technical choice](#intermediate-what-counts-as-a-technical-choice).
Advanced requires evidence of evaluation, design, leadership, optimization, or
standardization at broader scope; tenure and job title alone do not qualify.

Choose the highest level supported by concrete actions, task context, and the
candidate's contribution. Do not require a metric for every Basic example. A metric
alone does not establish Advanced competence. Do not infer personal contributions
from a team's achievements; the one exception is `APPLICATION.1.2` (see
[The least evidence for Basic](#the-least-evidence-for-basic)). Do not use education
prestige or demographic attributes. Evidence may support multiple groups only when each
mapping is justified separately. Missing evidence and contradictory evidence should be
recorded for adjudication.

## Boundary examples

These synthetic examples illustrate decisions; they are not training records.

- “Skills: ChatGPT, Python.” → TOOLS 0: names alone show no action.
- “Used ChatGPT to draft product descriptions and checked each output.” → TOOLS 1:
  concrete use and checking, without evidence of workflow integration.
- “Integrated an AI API into support triage and compared errors with the manual
  workflow.” → TOOLS 2 / APPLICATION 2 if the candidate's contribution is explicit.
- “Designed a monitored triage workflow; compared quality, cost and maintenance
  against manual triage before choosing the deployment.” → APPLICATION 3; verify
  the passage establishes design and evaluation rather than repeating a role title.
- “Developed an organizational AI policy and evaluated whether its controls reduced
  privacy incidents.” → ETHICS 3; use the full action/outcome passage as evidence.
- “Managed an AI team.” → no automatic Advanced label for any group.

The seed includes group-specific synthetic CV examples at levels 1–3. They illustrate
application of the thesis rules and are not real CV passages or pilot-validated examples.
Adjudication may refine accepted/rejected examples and determine whether particular
higher-level indicators require multiple spans.

## Pilot rules

In the 20-CV pilot, the two annotators disagreed on whether there was any evidence at all in
three kinds of case: what counts as AI, the least evidence for Basic, and the scope of DATA.
The adjudicator's decisions settled them, and v2 wrote them down as rules. Annotating the same
CVs again under v2 left four disagreements and showed where the wording was loose; v3 adds the
rules on technical choices, statistics, bots and DATA below. Examples are paraphrased from the
pilot CVs, most of which the annotators saw in Vietnamese translation, unless marked synthetic.

### What counts as AI

- A model fitted to data counts as AI work, whether it is machine learning, statistical or
  probabilistic: a classifier, a regression, forecasting or pricing model, a Markov-chain
  model. Each example below has its own span:
  - “Established a channel attribution model using a Markov chain.” → FOUNDATION 2
    (`FOUNDATION.2.1`).
  - “Implemented an improved price-formation algorithm to increase profit.” → APPLICATION 2
    (`APPLICATION.2.1`). It counts because the same CV, a lead data analyst's, lists
    developing mathematical models and algorithms for price formation. On its own, “an
    algorithm” is not AI work.
- A statistical test or a descriptive statistic is not a model. A/B-test significance,
  sample-size checks, averages and dashboards are DATA evidence. “Improved the A/B-testing
  process by applying bootstrap for significance and sample size, and found problems in group
  splitting.” → DATA 2 (`DATA.2.1`), not FOUNDATION. Forecasting or regression counts as a
  model only when the CV shows one: a bare “Forecasting, LTV analysis” is data analysis, not
  AI work.
- Work the CV places in a named AI field, such as machine learning, computer vision, NLP or
  speech recognition, counts as AI work even when the method is not described.
  “NLP of EN, FR and DE informational sources.” → APPLICATION 1 (`APPLICATION.1.1`).
- Building, configuring or deploying a chatbot or voice assistant is applying AI, even when
  the CV does not use the word AI. Take a chatbot to handle free text or speech unless the CV
  shows otherwise.
  - “Adapting to new technology (created an internal chatbot).” → APPLICATION 1
    (`APPLICATION.1.1`).
  - A bot that only sends notifications, or works through buttons, menus or fixed commands,
    is not AI work. “Wrote a Slack bot that posts failed builds to the team channel.”
    (synthetic) → APPLICATION 0.
  - A bare “bot”, “Telegram bots” or “Telegram Bot API” is not a chatbot.
- TOOLS is about using AI tools and services, such as ChatGPT, Copilot or an AI API.
  Building a chatbot is not evidence of using an AI tool. A programming library used to build
  something, such as OpenCV (`cv2`), scikit-learn or PyTorch, is not an AI tool either.
  “Automated Web Unity/Canvas applications using computer vision (the cv2 library).”
  → TOOLS 0 and APPLICATION 1 (`APPLICATION.1.1`).

### The least evidence for Basic

- One bullet that names an AI task and its context is enough for Basic, as in the NLP
  example above.
- A line in a list of duties counts as the candidate's own action (see
  [Labels and evidence](#labels-and-evidence)); the SQL example under
  [The scope of DATA](#the-scope-of-data) is one.
- A project the candidate took part in, described with the benefit AI brought to the work,
  supports APPLICATION 1 (`APPLICATION.1.2`) even when the candidate's own technical role is
  not stated. “Chatbot platform (improving the customer experience of financial products).”
  → APPLICATION 1. This exception is only for `APPLICATION.1.2`: every other indicator, and
  every level above Basic, needs the candidate's own contribution.

### Intermediate: what counts as a technical choice

Intermediate needs a technical choice or verification and the candidate's own role; thesis §2.3
accepts a project that describes its method. A passage shows a technical choice when it names
the method the candidate used for a stated task, or describes an improvement the candidate made
and put into use. The two model examples above are Intermediate for these reasons: the
Markov-chain model names its method, and the price-formation algorithm is an improvement put
into use. Without a method, a choice or a check, the same kind of work is Basic, like the
internal chatbot.

### The scope of DATA

DATA covers data work in general, not only data for AI. Thesis §1.2 defines the group as
evidence of collecting, cleaning, analysing, visualising or labelling data, or of decisions
based on data. The seed's level-1 rubric text for DATA says “hiểu hoặc sử dụng AI”
(understanding or using AI), the text all seven groups share; for DATA, read it as data work.
The next framework revision should correct it.

- Querying or analysing data for a stated work task is Basic, even when the CV does not name
  the database or system. Cite `DATA.1.1` for querying or extracting data, and `DATA.1.3` for
  describing it in tables or charts, including dashboards. cv-v1 has no Basic indicator for
  other analysis; cite the closer of the two. “My current responsibilities: conducting
  analytical work on the implementation of card projects; analysis of large volumes of
  information using SQL.” → DATA 1 (`DATA.1.1`), with the span on the SQL line; the line
  before it supplies the work task.
- `DATA.2.3` needs a project question the candidate answered on their own.
- These are not DATA evidence:
  - maintaining a database, typing or transferring records, or preparing data for upload.
    “Maintaining a database in MySQL: upload, editing and data preparation for mass
    uploading.” → DATA 0;
  - writing or supporting software that stores, moves or shows data, even when others use it
    for analysis. “Supported CRM marketing services for research and analysis of clients'
    target product groups; we use SQL databases and .NET.” → DATA 0;
  - market or competitor analysis that does not describe working with the data. “Competitor
    analysis: constant monitoring of prices and best practices helped increase sales.”
    → DATA 0.
- Labelling data for a model is DATA work, not data entry. cv-v1 has no indicator for it;
  cite `DATA.1.1`.

Two rules confirmed on 2026-12-06 extend this section. They cover user research, marketing
analytics, data pipelines and BI reports, and they narrow the software exclusion above: see
[Rules confirmed after the full run](#rules-confirmed-after-the-full-run).

## Pilot and review

The pilot ran on 2026-12-05 with the two LLM annotators described below, on 20 CVs from the
public resumes (source B) picked with a fixed seed. A person adjudicated the 9 groups where they
disagreed, and the decisions became the v2 rules. The same 20 CVs were then annotated again
under v2. Agreement rose (Krippendorff's α from 0.55 to 0.85), but the v2 figures are in-sample,
because the rules were drawn from these CVs. v3 writes rules for the cases behind the four
disagreements the rerun left. Under v3 the annotators agreed on every group of the 20 CVs except
two, which were adjacent levels. That is in-sample too: v3's examples come from these CVs, with
their levels. On the 254 Ready CVs outside the pilot, which v3 drew no rule from, α under v3
was 0.82 (95% CI 0.77–0.86), with 62 of 1,778 groups needing a person; the first 40 of them, a
held-out batch, gave 0.84. Figures are in [Phase 4](phase-4-progress.md#full-run-2026-12-06).
Cite the figure for the 254 CVs, not the pilot's, and state that it is agreement between two
LLMs, not between people. The rules v4 adds come from the full-run CVs and the second sample, so v4 has to be measured
on CVs outside them; agreement under v4 on those CVs is in-sample, like the pilot's.

The 20 pilot CVs must stay out of the test set: the rules and examples in this guide and in the
prompts were drawn from them. Record a one-line reason in the note field with every decision, so
that later rules can be traced to the decisions behind them.

The project owner confirmed expert approval of Appendices A/B; `cv-v1` is the active CV
version. Retain the draft and all indicator codes so existing annotations remain
interpretable. Use the admin editor to copy and review any later rubric revision.

## LLM annotation and adjudication (Phase 4)

The project owner decided on 2026-12-01 that two independently configured LLMs annotate each CV
under this guide, and that a person adjudicates (see [Phase 4](phase-4-progress.md)). Each guide
version has its own prompts:

| Guide | Prompts | Used for |
|---|---|---|
| `cv-guide-v1` | `rubric-v1`, `evidence-v1` | the pilot, 2026-12-05 |
| `cv-guide-v2` | `rubric-v2`, `evidence-v2` | the rerun of the pilot CVs, 2026-12-05 |
| `cv-guide-v3` (draft) | `rubric-v3`, `evidence-v3` | the second rerun of the pilot CVs, 2026-12-06, the full run and the second sample |
| `cv-guide-v4` | `rubric-v4`, `evidence-v4` | every Ready CV, from 2026-12-13 |

The [prompts](../src/cv_analyzer/annotation/prompts.py) carry a condensed form of the level
definitions, the rules in [Labels and evidence](#labels-and-evidence) and the
[pilot rules](#pilot-rules) and the
[rules from the full run and the second sample](#rules-from-the-full-run-and-the-second-sample),
with their examples and levels. They do not carry the
[boundary examples](#boundary-examples). Each CV is sent with the framework's indicators and
rubric. The LLMs quote evidence; the system locates each quote in the stored text, so spans keep
the offsets this guide requires.

LLM annotations count only under the guide version they were made with, so a new guide version
needs the CVs annotated again. A person's decisions stay in force across guide versions: they
are tied to the framework version.

A person decides a group at `/admin/annotation` when:

- the two levels differ by two or more;
- one annotator finds evidence and the other gives 0;
- a level 1–3 has no located span;
- a label is missing.

Adjacent non-zero levels take the lower one. Equal levels are kept. The label keeps both
annotators' spans, except any that cite an indicator above its level. When deciding, apply this
guide to the CV text, not to the annotators' rationales. Every level 1–3 needs at least one span with an
indicator of the same group at the label's level, and none above it. Use reason `correction` to
change a label both annotators agreed on, and `test_review` when confirming the groups of a
test-set CV. All seven groups of every test-set CV are confirmed by a person.

## Rules from the full run and the second sample

The 54 groups the full run left for a person were decided with ten rules (see
[Phase 4](phase-4-progress.md#full-run-2026-12-06)). Six of them read v3 or follow earlier
decisions, and v4 writes them down. The other four went beyond v3; the project owner confirmed
them on 2026-12-06, and a person deciding a group applied them from that date. After the second
sample, the project owner confirmed three more on 2026-12-13: on self-study courses, on
competitions, and on teaching, which follows a decision on the held-out batch. v4 includes all of
them, and so do its prompts. Examples are paraphrased from the CVs, most of which
the annotators saw in Vietnamese translation, unless marked synthetic.

### Readings of v3

- **A profile, summary or skills line counts only when it names a specific task**: what the AI
  or data work did, or for which project. Fields, tools, tenure or “various solutions” are
  general claims, level 0. A line in a list of duties is different: it counts as the candidate's
  action (see [Labels and evidence](#labels-and-evidence)).
  - “Two years of commercial experience in NLP, computer vision and recommender systems.” → 0.
  - “I have successfully designed and implemented various machine learning-based solutions for
    internal product development.” → 0.
- **A duty line that names analysing data or results for a stated job is Basic**, even when it
  names no tool or system (`DATA.1.1` or `DATA.1.3`, as in
  [The scope of DATA](#the-scope-of-data)).
- **Building or training models for a named target in a stated job or project is FOUNDATION 1**
  (`FOUNDATION.1.1`), even without a method. A named method or a check is needed for 2.
  - “Built models that predict customer default”, at a credit company. → FOUNDATION 1
    (`FOUNDATION.1.1`).
- **Work on or around an AI product needs the candidate's own AI-specific action.** Product,
  design or documentation work on an ML product, or being “involved in” an AI project, is not AI
  work on its own. The `APPLICATION.1.2` exception in
  [The least evidence for Basic](#the-least-evidence-for-basic) still applies.
  - A product manager of an ML app who describes only product tasks. → APPLICATION 0.
- **A bare mention does not show AI work**: “text mining” with no task or method, or “building
  predictive models” with no target, in a list of analysis tasks. → 0.
- **TOOLS does not need the tool's name** when the CV shows AI used for a specific deliverable.
  - A brand mascot the candidate made with AI. → TOOLS 1 (`TOOLS.1.1`).

### Rules confirmed after the full run

- **User research, customer feedback and marketing analytics** count as collecting data
  (`DATA.1.1`) when the CV describes working with the data. Competitor analysis that does not is
  still 0, as in [The scope of DATA](#the-scope-of-data).
  - “Conducted five interviews with target users, identified the main problems and how to solve
    them, and analysed the results.” → DATA 1 (`DATA.1.1`).
  - “Determined customer satisfaction through feedback loops, NPS and VOC.” → DATA 1
    (`DATA.1.1`).
  - “SimilarWeb analysis (geographic distribution, gender and age)”, in a course's final
    project. → DATA 1 (`DATA.1.1`).
- **Data pipelines and BI reports are DATA work.** A data-engineering pipeline that processes or
  merges data maps to `DATA.2.2` and `DATA.3.1`. When the passage does not show what those levels
  need, the pipeline is Basic: cite the closest Basic indicator, as in the first example. A BI
  report or OLAP cube describes data like a dashboard (`DATA.1.3`). Writing or supporting software
  that only handles data, such as the CRM in [The scope of DATA](#the-scope-of-data), is still not
  DATA work, and neither is an AI feature such as automatic labelling.
  - “Processing and merging live data (asyncio + multiprocessing)” and “building new pipelines
    from scratch (pyspark/pandas)”. → DATA 1 (`DATA.1.1`).
  - “Developing reports and cubes in BIDS (SSRS, SSAS), 2 years.” → DATA 1 (`DATA.1.3`).
  - Automatic labelling of videos, one of the functions of a video-analysis system the candidate
    built. → DATA 0; the system is APPLICATION evidence.
- **CRITICAL_THINKING counts checks on the output of AI the candidate uses or tests**, such as an
  AI service, or models handed to them for validation. Evaluating a model the candidate built is
  FOUNDATION or APPLICATION evidence.
  - In an OCR project: “investigated the capabilities and limits of MS Form Recognizer”, then
    trained models with it. → CRITICAL_THINKING 1 (`CRITICAL_THINKING.1.3`).
  - A QA engineer's “results analysis and conclusions of validation, for improving AI models”.
    → CRITICAL_THINKING 1 (`CRITICAL_THINKING.1.3`).
  - “Video classification: reached 95% recall on the positive class with inference under 20 ms”,
    for a model the candidate built. → CRITICAL_THINKING 0; it counts under FOUNDATION and
    APPLICATION.


### Courses, competitions and teaching

- **Coursework counts at Basic under FOUNDATION or APPLICATION only with a concrete product**,
  such as a project, a thesis topic or labs. This is the condition
  [Labels and evidence](#labels-and-evidence) sets for coursework. Coursework within a degree
  needs a product for FUTURE_OF_WORK too (`FUTURE_OF_WORK.1.3`, AI learning with specified
  content); confirmed 2026-12-06.
  - “Deep-learning school, autumn 2021 (in progress): built a model that classifies fake videos”
    and “Tweet sentiment analysis, spring 2019: the final project of the course”.
    → FUTURE_OF_WORK 1 (`FUTURE_OF_WORK.1.3`).
  - “My programme included many AI subjects, with a graduation thesis on detecting vehicle
    licence plates.” → FUTURE_OF_WORK 1 (`FUTURE_OF_WORK.1.3`); the same line supports
    FOUNDATION 1 (`FOUNDATION.1.1`).
  - “Took several courses in data analysis and ML during my PhD.” → FUTURE_OF_WORK 0: no
    product.
- **Self-study AI courses count for FUTURE_OF_WORK 1 without a product** (`FUTURE_OF_WORK.1.3`);
  confirmed 2026-12-13. A self-study course is one the candidate takes on their own initiative:
  an online course, specialisation, nanodegree or certificate programme, or any course outside a
  degree. Its title or description must name AI content: AI, machine learning, deep learning,
  data science, computer vision or NLP. One line in a list of courses or certificates is enough;
  for this group only, that is the exception to “a certificate title alone is insufficient”. For
  any other group, a course still needs a product.
  - “For the last 1.5 years I have been teaching myself DS/ML and completed several courses in
    data science and web analytics, with Coursera certificates.” → FUTURE_OF_WORK 1
    (`FUTURE_OF_WORK.1.3`).
  - “Coursera specialization: Machine Learning & Data Analysis Specialization, Deep Learning
    Specialization.” → FUTURE_OF_WORK 1 (`FUTURE_OF_WORK.1.3`).
  - A course in affiliate marketing, React or motion design. → FUTURE_OF_WORK 0: not AI.
- **AI competitions and hackathons count as AI learning: FUTURE_OF_WORK 1** (`FUTURE_OF_WORK.1.3`)
  and no higher on that basis; confirmed 2026-12-13. This covers Kaggle competitions and
  hackathons with a machine-learning task. The work done there can count for other groups by the
  other rules.
  - “Have Kaggle projects (NN, XGBoost).” → FUTURE_OF_WORK 1 (`FUTURE_OF_WORK.1.3`).
  - “1st place at a hackathon, computer-vision track: classifying banknote images.”
    → FUTURE_OF_WORK 1 (`FUTURE_OF_WORK.1.3`); the classifier is APPLICATION evidence too.
- **Teaching an AI subject is FOUNDATION 1** (`FOUNDATION.1.1`), following a decision on the
  held-out batch; confirmed 2026-12-13. It is not self-study, so it is not FUTURE_OF_WORK evidence on that basis.
  - Teaching regression with Monte Carlo simulation. → FOUNDATION 1 (`FOUNDATION.1.1`).

## Versions

- **v1** (2026-10-12): labels, evidence rules and boundary examples; approved by the expert.
- **v2** (2026-12-05): the pilot rules on what counts as AI, the least evidence for Basic and
  the scope of DATA; confirmed by the project owner.
- **v3** (draft, 2026-12-06), after the v2 rerun:
  - a line in a list of duties counts as the candidate's own action, and task context may come
    from elsewhere in the CV;
  - spans cite an indicator at the label's level, and none above it;
  - naming the method used, or an improvement put into use, is the technical choice
    Intermediate needs;
  - statistical tests and descriptive statistics are DATA, not models; named AI fields count
    without a method;
  - notification, button and command bots, and bare “bots”, are not chatbots;
  - querying data with SQL is `DATA.1.1` whether or not the source is named; software that
    others analyse data with, and competitor analysis without data work, are not DATA;
    labelling is;
  - this guide overrides the seed's DATA rubric text;
  - the `APPLICATION.1.2` exception covers that indicator only;
  - the pilot examples follow their sources and give each label its own span;
  - the pilot CVs stay out of the test set, and every decision carries a note.
- **v4** (2026-12-13, confirmed as final by the project owner), after the full run and the second sample:
  - the six readings of v3 the full run's decisions used: profile lines, analysis duty lines,
    model work for a named target, work around an AI product, bare mentions, and TOOLS without a
    tool name;
  - the four rules confirmed on 2026-12-06: user research and marketing analytics, pipelines and
    BI reports, coursework with a product, and CRITICAL_THINKING;
  - the three rules confirmed on 2026-12-13: self-study AI courses, a list of AI course titles
    included; competitions and hackathons; and teaching an AI subject as FOUNDATION 1;
  - new prompts `rubric-v4` and `evidence-v4`. It has to be measured on newly sampled profiles,
    because its rules come from the full-run CVs and the second sample.
