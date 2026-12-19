"""Read chat prompts from the homelab MLflow prompt registry over REST.

The server only has the slim mlflow-tracing client (the full mlflow package costs ~200 MB of RAM for
pandas/scipy/pyarrow it never uses), so prompts are read with plain HTTP calls.

A prompt reference is one of:
  name@alias   — the version an alias points at (the live generator uses `@production`)
  name/3       — a fixed version
  name         — the newest version
"""
from __future__ import annotations

import json
import re

import httpx

from .config import settings

GENERATOR_PROMPT = "echovault-flashcard-generator"
_REF = re.compile(r"^(?P<name>[\w.-]+)(?:@(?P<alias>[\w.-]+)|/(?P<version>\d+))?$")


class PromptNotFound(LookupError):
    pass


def parse_ref(ref: str) -> tuple[str, str | None, str | None]:
    m = _REF.match(ref.strip())
    if not m:
        raise ValueError(f"bad prompt reference {ref!r} — use name@alias, name/<version> or name")
    return m["name"], m["alias"], m["version"]


def _base() -> str:
    return settings.mlflow_tracking_uri.rstrip("/") + "/api/2.0/mlflow"


def _get(path: str, params: dict) -> dict:
    resp = httpx.get(_base() + path, params=params, timeout=10, follow_redirects=True)
    if resp.status_code in (400, 404):
        raise PromptNotFound(resp.json().get("message", resp.text) if resp.content else str(resp.status_code))
    resp.raise_for_status()
    return resp.json()


def system_text(version: dict) -> str | None:
    """The system message of a registry prompt version (or the whole text for a plain-text prompt)."""
    tags = {t["key"]: t["value"] for t in version.get("tags", [])}
    text = tags.get("mlflow.prompt.text")
    if text is None:
        return None
    try:
        messages = json.loads(text)
    except json.JSONDecodeError:
        return text
    if isinstance(messages, list):
        return next((m.get("content") for m in messages if isinstance(m, dict) and m.get("role") == "system"), None)
    return None


def fetch_version(ref: str) -> dict:
    """The registry model-version record a reference points at."""
    name, alias, version = parse_ref(ref)
    if alias:
        return _get("/registered-models/alias", {"name": name, "alias": alias})["model_version"]
    if version:
        return _get("/model-versions/get", {"name": name, "version": version})["model_version"]
    versions = _get("/registered-models/get", {"name": name})["registered_model"].get("latest_versions", [])
    if not versions:
        raise PromptNotFound(f"{name} has no versions")
    return max(versions, key=lambda v: int(v["version"]))


def fetch_prompt(ref: str) -> tuple[str, str]:
    """(system prompt, version number) for a reference."""
    v = fetch_version(ref)
    text = system_text(v)
    if not text:
        raise PromptNotFound(f"{ref} has no system message")
    return text, str(v["version"])


def list_versions(name: str = GENERATOR_PROMPT) -> list[dict]:
    """[{version, aliases, description, created}] newest first, for the experiment pickers.

    MLflow 3 hides prompts from model-versions/search, so this walks versions 1..latest."""
    rm = _get("/registered-models/get", {"name": name})["registered_model"]
    latest = max((int(v["version"]) for v in rm.get("latest_versions", [])), default=0)
    aliases: dict[str, list[str]] = {}
    for a in rm.get("aliases", []):
        aliases.setdefault(str(a["version"]), []).append(a["alias"])
    out = []
    for n in range(latest, 0, -1):
        try:
            v = _get("/model-versions/get", {"name": name, "version": str(n)})["model_version"]
        except PromptNotFound:
            continue  # deleted version
        out.append({"version": str(n), "aliases": sorted(aliases.get(str(n), [])),
                    "description": v.get("description", ""), "created": v.get("creation_timestamp")})
    return out
