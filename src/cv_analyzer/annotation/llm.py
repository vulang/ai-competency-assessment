"""OpenAI-compatible chat client for the two annotators.

Each annotator is a profile read from the environment, CV_ANNOTATOR_<A|B>_*: BASE_URL, MODEL, API_KEY,
PROMPT, TEMPERATURE, SEED, JSON_MODE. Unset values fall back to CV_LLM_BASE_URL, CV_LLM_MODEL and
CV_LLM_API_KEY, so one endpoint can serve both annotators. A uses prompt rubric-v3 and B evidence-v3
by default; two profiles with the same model and prompt are refused, because they would not be
independent annotators. Any OpenAI-compatible endpoint works: OpenAI, or self-hosted vLLM.
"""
import os
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from .prompts import PROMPT_VERSIONS

ANNOTATORS = ("A", "B")
_DEFAULT_PROMPTS = {"A": "rubric-v3", "B": "evidence-v3"}


class LlmUnavailable(Exception):
    pass


@dataclass(frozen=True)
class AnnotatorProfile:
    name: str
    base_url: str
    model: str
    api_key: str
    prompt_version: str
    temperature: float = 0.0
    seed: int | None = 7
    json_mode: bool = True
    timeout_seconds: float = 120.0

    def public(self) -> dict:
        """What is recorded with an annotation; never the key."""
        return {"annotator": self.name, "model": self.model, "prompt_version": self.prompt_version,
                "temperature": self.temperature, "seed": self.seed, "endpoint_host": urlparse(self.base_url).hostname}


def load_profiles(env=None) -> dict[str, AnnotatorProfile]:
    """Configured profiles by name; an annotator without a model is left out."""
    env = os.environ if env is None else env
    profiles = {}
    for name in ANNOTATORS:
        def get(key, default=None):
            return env.get(f"CV_ANNOTATOR_{name}_{key}") or env.get(f"CV_LLM_{key}") or default
        model = get("MODEL")
        if not model:
            continue
        prompt = env.get(f"CV_ANNOTATOR_{name}_PROMPT") or _DEFAULT_PROMPTS[name]
        if prompt not in PROMPT_VERSIONS:
            raise ValueError(f"CV_ANNOTATOR_{name}_PROMPT must be one of {', '.join(PROMPT_VERSIONS)}")
        seed = env.get(f"CV_ANNOTATOR_{name}_SEED", "7")
        profiles[name] = AnnotatorProfile(
            name=name, base_url=get("BASE_URL", "https://api.openai.com/v1").rstrip("/"), model=model,
            api_key=get("API_KEY", ""), prompt_version=prompt,
            temperature=float(env.get(f"CV_ANNOTATOR_{name}_TEMPERATURE", "0")),
            seed=int(seed) if seed.strip() else None,
            json_mode=env.get(f"CV_ANNOTATOR_{name}_JSON_MODE", "true").lower() != "false",
            timeout_seconds=float(get("TIMEOUT_SECONDS", "120")))
    if len(profiles) == 2 and (profiles["A"].model, profiles["A"].prompt_version) == (
            profiles["B"].model, profiles["B"].prompt_version):
        raise ValueError("Annotators A and B need a different model or prompt to be independent")
    return profiles


def complete(profile: AnnotatorProfile, messages: list[dict]) -> tuple[str, dict]:
    """The assistant reply and token usage. Errors carry the status only: a body may echo the request."""
    payload = {"model": profile.model, "messages": messages, "temperature": profile.temperature}
    if profile.seed is not None:
        payload["seed"] = profile.seed
    if profile.json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {profile.api_key}"} if profile.api_key else {}
    try:
        response = httpx.post(f"{profile.base_url}/chat/completions", json=payload, headers=headers,
                              timeout=profile.timeout_seconds)
    except httpx.HTTPError as exc:
        raise LlmUnavailable(type(exc).__name__) from None
    if response.status_code != 200:
        raise LlmUnavailable(f"status {response.status_code}")
    try:
        body = response.json()
        content = body["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError):
        raise LlmUnavailable("malformed response") from None
    return content, body.get("usage") or {}
