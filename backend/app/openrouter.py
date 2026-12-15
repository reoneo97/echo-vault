import asyncio
import logging
import re
import time

import json

import httpx
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

from .config import settings
from .utils.llm_retry import make_openrouter_model

logger = logging.getLogger(__name__)

PROMPT_LOAD_ATTEMPTS = 3
PROMPT_RETRY_SECONDS = 2


def normalize_image_refs(text: str) -> str:
    """Convert any LLM-invented image reference formats to Obsidian ![[filename]] syntax."""
    text = re.sub(r'@\{\{([^}]+)\}\}', r'![[\1]]', text)
    text = re.sub(r'\{\{([^}]+\.(?:png|jpg|jpeg|gif|webp|bmp))\}\}', r'![[\1]]', text, flags=re.IGNORECASE)
    return text


model = make_openrouter_model(settings.openrouter_model, settings.openrouter_api_key)

GENERATION_SETTINGS = ModelSettings(
    temperature=settings.temperature,
    top_p=settings.top_p,
    max_tokens=settings.max_tokens,
    extra_body={
        "reasoning": {"enabled": settings.generator_reasoning},
        "provider": {
            "ignore": settings.openrouter_ignore_providers,
            "sort": settings.openrouter_provider_sort,
            "quantizations": settings.openrouter_quantizations,
        },
    },
)

# Fallback used when the MLflow registry is unreachable at startup
_FLASHCARD_PROMPT_FALLBACK = """You are a flashcard generator. Given new content from a user's notes, \
create flashcards that test understanding of the key concepts.

Prefer multiple_choice and true_false cards wherever possible — only use standard when the \
concept genuinely requires a free-form written response (e.g. open-ended explanations, \
multi-step derivations, or subjective analysis).

Card types:

- "multiple_choice": A question with exactly 4 answer options and one correct answer. \
ALWAYS use this for facts, definitions, classifications, comparisons, numerical values, \
or any question with a single objectively correct answer. \
Generate distractors that are clearly and unambiguously wrong for this specific question — \
they should be plausible enough to require thought, but must not be partially correct, \
a superset, or a generalisation of the correct answer. \
Prefer distractors drawn from specific peer-level concepts in the notes (e.g. other \
algorithms, other values, other named techniques at the same level of abstraction). \
Set "options" to a list of exactly 4 strings and "correct_answer" to the exact text of \
the correct option.

- "true_false": A statement that is clearly true or false based on the notes. \
Use for common misconceptions, negations of facts, or boundary conditions. \
Set "answer" to "True" or "False" followed by a one-sentence explanation, \
and "correct_answer" to exactly "True" or "False".

- "standard": A question requiring a written answer. Reserve for explanations, \
mechanisms, trade-offs, or multi-part reasoning that cannot be reduced to a single choice.

Rules:
- Aim for at least 60% multiple_choice and 20% true_false across the cards you generate.
- Focus on the most important concepts only.
- Make questions specific and unambiguous.
- For multiple_choice, distractors must be plausible — drawn from real terms in the notes, \
not obviously wrong.
- Do not generate cards for trivial or obvious facts."""


def _registry_system_prompt(name: str) -> tuple[str, str] | None:
    """(system prompt, version) of the newest version of a chat prompt in the MLflow registry.

    Read over MLflow's REST API so the server only needs the slim mlflow-tracing client
    (the full mlflow package costs ~200 MB of RAM for pandas/scipy/pyarrow it never uses)."""
    base = settings.mlflow_tracking_uri.rstrip("/")
    resp = httpx.get(f"{base}/api/2.0/mlflow/registered-models/get", params={"name": name},
                     timeout=10, follow_redirects=True)
    resp.raise_for_status()
    versions = resp.json()["registered_model"].get("latest_versions", [])
    if not versions:
        return None
    latest = max(versions, key=lambda v: int(v["version"]))
    tags = {t["key"]: t["value"] for t in latest.get("tags", [])}
    text = tags.get("mlflow.prompt.text")
    if text is None:
        return None
    try:
        messages = json.loads(text)
    except json.JSONDecodeError:
        return text, latest["version"]  # plain text prompt
    if isinstance(messages, list):
        system = next((m.get("content") for m in messages if isinstance(m, dict) and m.get("role") == "system"), None)
        return (system, latest["version"]) if system else None
    return None


def _load_flashcard_prompt() -> str:
    """Load the system prompt from the MLflow registry; fall back to the hardcoded string."""
    # A few retries: right after a restart the Tailscale resolver can briefly fail to resolve
    # mlflow.reoneo.dev, and the prompt is loaded once per process.
    for attempt in range(PROMPT_LOAD_ATTEMPTS):
        try:
            found = _registry_system_prompt("echovault-flashcard-generator")
            if found:
                logger.info("Loaded flashcard prompt from MLflow registry (version=%s)", found[1])
                return found[0]
            break
        except Exception as e:
            if attempt + 1 < PROMPT_LOAD_ATTEMPTS:
                time.sleep(PROMPT_RETRY_SECONDS)
                continue
            logger.warning("Could not load prompt from MLflow registry, using fallback: %s", e)
    return _FLASHCARD_PROMPT_FALLBACK


# Appended in code (not in the registry prompt) so it applies whichever registry version loads.
CARD_CONTEXT_PROMPT = """

Context fields — fill these for EVERY card; they are shown to the learner after they answer:
- "explanation": 2-3 sentences on WHY the correct answer is correct (for true_false: why the \
statement is true or false). Explain the mechanism or reasoning from the note; do not just restate the answer.
- "option_rationales" (multiple_choice only): exactly one short sentence per option, in the same \
order as "options", saying why that option is correct or specifically why it is wrong.
- "source_excerpt": 1-4 consecutive sentences copied VERBATIM from the note that support the answer. \
Copy the text exactly; do not paraphrase or join non-adjacent sentences."""

FLASHCARD_PROMPT = _load_flashcard_prompt() + CARD_CONTEXT_PROMPT

HEALTH_PROMPT = "Say hello and confirm this connection is working. Give a short introduction about yourself"

health_agent = Agent(
    model,
    system_prompt=settings.system_prompt,
)


async def agent_health_stream():
    yield "<html><body><pre>"
    async with health_agent.run_stream(HEALTH_PROMPT, output_type=str) as result:
        async for text in result.stream_text(delta=True):
            yield text
            await asyncio.sleep(0)
    yield "</pre></body></html>"
