"""Compile concept definitions from the source material.

A concept hub is either *compiled* (high level — contains a short definition
extracted from the document, user-facing) or *empty* (low level — a bare
structural node for the ontology). This module produces the definitions: for a
set of important concepts it asks the LLM for a concise, grounded definition in
one call, returning name -> definition. The pipeline writes those into the hub
notes, which makes them compiled and bumps them to level 1.

Backend-aware (reuses the classifier's Gemini/Claude client), same shape as
structure.py. A dry run with the heuristic classifier compiles nothing.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from .config import Config
from .models import Document
from .noteio import safe_name


class _DefModel(BaseModel):
    name: str = Field(description="The concept name, exactly as given.")
    definition: str = Field(description="1-3 sentence definition, in the material's "
                                        "language, grounded in the material where possible.")


class _DefsModel(BaseModel):
    definitions: list[_DefModel]


_SYSTEM = (
    "You write concise encyclopedic definitions for domain concepts, grounded in "
    "the provided course material. For each requested concept, write 1-3 sentences "
    "in the same language as the material. Prefer how the material itself frames the "
    "concept; if the material doesn't cover it, give a careful, correct domain "
    "definition. Return a definition for every requested concept."
)


def compile_definitions(config: Config, classifier, document: Document,
                        names: list[str]) -> dict[str, str]:
    """Return {sanitized concept name -> definition} for the given concepts."""
    names = sorted({n for n in names if n.strip()})
    if not names:
        return {}
    if classifier.__class__.__name__ == "HeuristicClassifier":
        return {}
    client = getattr(classifier, "client", None)
    if client is None:
        return {}

    material = "\n\n".join(f"## {s.title}\n{s.text}" for s in document.sections if s.text.strip())
    prompt = (
        "Define each of these concepts (1-3 sentences each), grounded in the "
        f"material below where possible:\n{', '.join(names)}\n\n"
        f"Material:\n{material[:14000]}"
    )
    try:
        if config.backend == "gemini":
            out = _gemini(client, config, prompt)
        else:
            out = _anthropic(client, config, prompt)
    except Exception:
        return {}

    requested = {safe_name(n) for n in names}
    result: dict[str, str] = {}
    for d in out.definitions:
        key = safe_name(d.name)
        if key in requested and d.definition.strip():
            result[key] = d.definition.strip()
    return result


def _gemini(client, config: Config, prompt: str) -> _DefsModel:
    from google.genai import types
    resp = client.models.generate_content(
        model=config.model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=_SYSTEM,
            response_mime_type="application/json",
            response_schema=_DefsModel,
        ),
    )
    out = resp.parsed
    if not isinstance(out, _DefsModel):
        return _DefsModel.model_validate_json(resp.text)
    return out


def _anthropic(client, config: Config, prompt: str) -> _DefsModel:
    resp = client.messages.parse(
        model=config.model,
        max_tokens=8000,
        thinking={"type": "adaptive"},
        output_config={"effort": config.effort},
        system=_SYSTEM,
        messages=[{"role": "user", "content": prompt}],
        output_format=_DefsModel,
    )
    return resp.parsed_output
