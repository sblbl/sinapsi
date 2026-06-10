"""Concept elaboration — write the rich body of each Concept (piece).

A Concept note should *tell what that piece contains*, richer than a Definition.
This pass takes each classified piece together with its section text and asks the
LLM, in one batched call, for a grounded multi-sentence explanation. Results are
correlated back by index and stored on `AtomicPiece.elaboration`.

Backend-aware (reuses the classifier's Gemini/Claude client), same shape as
structure.py / compile.py. A dry run with the heuristic classifier elaborates
nothing.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from . import taxonomy as tax
from .config import Config


class _ElabItem(BaseModel):
    index: int = Field(description="The piece index, exactly as given.")
    text: str = Field(description="The actual core knowledge of the piece (the content "
                                  "itself), in the material's language, in the form required "
                                  "by its knowledge type. Markdown allowed (lists, etc.).")


class _ElabModel(BaseModel):
    elaborations: list[_ElabItem]


# How to render the ACTUAL content for each Bloom knowledge code.
_FORMAT = {
    "AA": "Give each key term followed by its concise definition.",
    "AB": "State the specific facts, values, names, dates, or elements explicitly.",
    "BA": "Give the actual categories/classes and state what belongs to each.",
    "BB": "State the actual principle/law/generalization and what it asserts.",
    "BC": "Lay out the actual model/structure/theory and how its parts relate.",
    "CA": "Write the procedure as an explicit, ordered numbered list of steps.",
    "CB": "Give the actual method/technique as concrete steps or rules.",
    "CC": "State the actual criteria/conditions for when to apply which procedure.",
    "DA": "State the actual strategy, concretely.",
    "DB": "State the actual cognitive-task knowledge, concretely.",
    "DC": "State the actual self-knowledge point, concretely.",
}

_SYSTEM = (
    "You write the ACTUAL CORE KNOWLEDGE of each piece for a study vault — the "
    "content itself, the way a concise textbook would state it. Do NOT describe "
    "what the piece is about: never write meta sentences like 'This piece "
    "defines / illustrates / describes / covers …'. Write the knowledge directly, "
    "in the same language as the material. Use the provided context as the basis; "
    "when the context is terse (e.g. slide bullets or just a title), supply the "
    "standard, correct domain knowledge for that specific topic — stay consistent "
    "with the material and strictly on-topic. NEVER answer that information is "
    "unavailable or not in the context; always provide the real knowledge. Match "
    "the FORM to the stated knowledge type (a procedure becomes a numbered list, "
    "a classification becomes the actual categories). Complete but no filler."
)


def elaborate_pieces(config: Config, classifier,
                     items: list[tuple[str, str, str]]) -> dict[int, str]:
    """items = [(title, context, knowledge_code), ...]. Returns {index -> content}."""
    if not items:
        return {}
    if classifier.__class__.__name__ == "HeuristicClassifier":
        return {}
    client = getattr(classifier, "client", None)
    if client is None:
        return {}

    blocks = []
    for i, (title, context, code) in enumerate(items):
        leaf = tax.LEAVES.get(code)
        kind = f"{code} ({leaf.name})" if leaf else code
        fmt = _FORMAT.get(code, "State the actual content directly.")
        blocks.append(
            f"Piece {i} — type {kind}: {title}\n"
            f"Form: {fmt}\n"
            f"Context: {' '.join(context.split())[:1500]}"
        )
    prompt = ("Write the actual core knowledge for each piece below, in the required "
              "form. Do not describe the piece — state its content.\n\n" + "\n\n".join(blocks))

    try:
        if config.backend == "gemini":
            out = _gemini(client, config, prompt)
        else:
            out = _anthropic(client, config, prompt)
    except Exception:
        return {}
    return {e.index: e.text.strip() for e in out.elaborations
            if 0 <= e.index < len(items) and e.text.strip()}


def _gemini(client, config: Config, prompt: str) -> _ElabModel:
    from google.genai import types
    resp = client.models.generate_content(
        model=config.model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=_SYSTEM,
            response_mime_type="application/json",
            response_schema=_ElabModel,
        ),
    )
    out = resp.parsed
    if not isinstance(out, _ElabModel):
        return _ElabModel.model_validate_json(resp.text)
    return out


def _anthropic(client, config: Config, prompt: str) -> _ElabModel:
    resp = client.messages.parse(
        model=config.model,
        max_tokens=12000,
        thinking={"type": "adaptive"},
        output_config={"effort": config.effort},
        system=_SYSTEM,
        messages=[{"role": "user", "content": prompt}],
        output_format=_ElabModel,
    )
    return resp.parsed_output
