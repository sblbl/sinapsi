"""Stage 4: classify sections and figures against the Bloom knowledge dimension.

`Classifier` is the swappable interface. `GeminiClassifier` is the production
implementation (text classification + figure vision via the Google Gen AI SDK,
using structured outputs / `response_schema`). `HeuristicClassifier` is a
dependency-free stub used by tests and for dry runs without an API key.
"""

from __future__ import annotations

import os
import sys
import time
from typing import Optional, Protocol

from pydantic import BaseModel, Field

from . import taxonomy as tax
from .config import Config
from .models import (
    AtomicPiece, Figure, GraphEdge, GraphNode, Section,
    SectionClassification, FigureClassification,
)

# --- batch poll progress -----------------------------------------------------

class BatchProgress:
    """Live stderr progress for a polling batch job.

    A `--batch` run blocks for minutes-to-hours while a provider works the
    queue. Without this the terminal looks frozen (see the poll loops below).
    Prints the job id on submit, then a carriage-return-updated line with the
    current state and elapsed time on every poll, committing a fresh line to
    scrollback whenever the state transitions, and a final summary on end.

    Set ``SINAPSI_BATCH_QUIET=1`` to silence it (e.g. for tests/CI).
    """

    def __init__(self, label: str, job_id: str, *, stream=None):
        self.label = label
        self.job_id = job_id
        self.stream = stream if stream is not None else sys.stderr
        self.quiet = os.environ.get("SINAPSI_BATCH_QUIET") == "1"
        self.start = time.monotonic()
        self.last_state: Optional[str] = None
        self._emit(f"[{label}] submitted batch {job_id}\n")

    def _emit(self, text: str, *, end: str = "") -> None:
        if self.quiet:
            return
        print(text, file=self.stream, end=end, flush=True)

    def _elapsed(self) -> str:
        m, s = divmod(int(time.monotonic() - self.start), 60)
        return f"{m:d}m{s:02d}s"

    def poll(self, state: str) -> None:
        """Report the current job state; call once per poll iteration."""
        if state != self.last_state and self.last_state is not None:
            self._emit("\n")  # commit the prior state's line to scrollback
        self.last_state = state
        self._emit(f"\r[{self.label}] {state}  {self._elapsed()} elapsed   ")

    def done(self, state: str) -> None:
        self._emit(f"\n[{self.label}] {state} after {self._elapsed()}\n")


# --- structured-output schemas (what the model is constrained to return) -----

_KNOWLEDGE_VALUES = tax.KNOWLEDGE_CODES
_PROCESS_VALUES = tax.COGNITIVE_NAMES
_DIAGRAM_KINDS = (
    "cyclic-flow", "linear-flow", "schematic", "chart", "structure",
    "micrograph", "other",
)


class _PieceModel(BaseModel):
    summary: str = Field(description="A concise, specific title for this knowledge piece "
                                     "(used as the note name), e.g. 'Fermentazione lattica'.")
    knowledge_code: str = Field(description=f"Exactly one of: {', '.join(_KNOWLEDGE_VALUES)}.")
    cognitive_process: str = Field(description=f"Exactly one of: {', '.join(_PROCESS_VALUES)}.")
    rationale: str = Field(description="Brief justification for the chosen code.")
    definitions: list[str] = Field(
        default_factory=list,
        description="Domain term names this piece references (e.g. 'ATP', 'Glicolisi'). "
                    "Proper concept names, not generic words.",
    )
    is_subject_content: bool = Field(
        default=True,
        description="True only for actual subject-matter knowledge. False for the "
                    "book's ancillary/companion material — instructions for accessing "
                    "online/digital resources, access codes, companion-website or app "
                    "descriptions, lists of available videos/quizzes/self-assessment "
                    "tools, instructor supplements, 'how to use this book', ordering/"
                    "copyright/front-matter, indexes, or marketing of study aids. "
                    "These must NOT become notes.",
    )


class _SectionModel(BaseModel):
    pieces: list[_PieceModel] = Field(
        description="3 to 6 coherent, coarse knowledge pieces covering the section "
                    "(not one per sentence) — each a meaningful sub-unit.",
    )


class _NodeModel(BaseModel):
    id: str
    label: str


class _EdgeModel(BaseModel):
    source: str
    target: str
    label: str = ""


class _FigureModel(BaseModel):
    diagram_kind: str = Field(description=f"One of: {', '.join(_DIAGRAM_KINDS)}.")
    knowledge_codes: list[str] = Field(description=f"Subset of: {', '.join(_KNOWLEDGE_VALUES)}.")
    cognitive_processes: list[str] = Field(description=f"Subset of: {', '.join(_PROCESS_VALUES)}.")
    depicts: list[str] = Field(default_factory=list, description="Concept names the figure is about.")
    alt_text: str = Field(description="Searchable description of what the figure shows.")
    caption: str = Field(default="", description="Verbatim caption text if present, else ''.")
    is_content: bool = Field(
        default=True,
        description="True only for substantive content figures (diagrams, charts, "
                    "photographs, micrographs, illustrations of the subject matter). "
                    "False for non-content imagery: publisher/brand logos, icons, "
                    "buttons, decorative borders/backgrounds, headers/footers, "
                    "navigation chrome, or pure typography.")
    is_useful: bool = Field(
        default=True,
        description="True only if the figure is a DIAGRAM/CHART/SCHEMATIC/GRAPH/STRUCTURE "
                    "carrying information, OR is explicitly referred to by the surrounding "
                    "text. False for illustration-only images: decorative photos, artwork/"
                    "paintings, stock or mood imagery, chapter-opener pictures — anything "
                    "purely illustrative that the text does not rely on.")
    low_confidence: bool = Field(default=False, description="True if the figure was hard to read/interpret.")
    is_process: bool = Field(default=False, description="True only for pathway/cycle/flow diagrams.")
    nodes: list[_NodeModel] = Field(default_factory=list, description="Process nodes (only if is_process).")
    edges: list[_EdgeModel] = Field(default_factory=list, description="Directed edges (only if is_process).")


# --- interface ----------------------------------------------------------------

class Classifier(Protocol):
    def classify_section(self, section: Section, document_title: str) -> SectionClassification: ...
    def classify_figure(self, figure: Figure, context: str) -> Optional[FigureClassification]: ...


# --- taxonomy reference text (shared system instruction) ---------------------

def _taxonomy_reference() -> str:
    lines = ["KNOWLEDGE DIMENSION (pick exactly one leaf code per atomic piece):"]
    for cat in tax.CATEGORIES.values():
        lines.append(f"  {cat.code} — {cat.name}: {cat.definition}")
        for leaf in tax.LEAVES.values():
            if leaf.parent == cat.code:
                ex = f" e.g. {', '.join(leaf.examples)}" if leaf.examples else ""
                lines.append(f"    {leaf.code} — {leaf.name}: {leaf.definition}{ex}")
    lines.append("")
    lines.append("COGNITIVE-PROCESS AXIS (independent; pick one per piece):")
    for proc in tax.COGNITIVE_PROCESSES.values():
        lines.append(f"  {proc.name}: {proc.definition}")
    lines.append("")
    lines.append(
        "RULE: one code per atomic piece. Resolve ties by dominant cognitive "
        "demand — knowing *that* -> A/B; knowing *how/when* -> C; about one's "
        "own cognition -> D."
    )
    return "\n".join(lines)


_SECTION_SYSTEM = (
    "You classify educational material against the Revised Bloom knowledge "
    "dimension. Decompose the section into 3-6 COARSE, coherent knowledge pieces "
    "(meaningful sub-units, not one per sentence). For each piece: give a concise "
    "specific title, assign exactly one knowledge code and one cognitive process, "
    "and list the domain terms it references. Use only the codes/processes listed."
    "\n\nIGNORE the book's ancillary/companion material: set is_subject_content="
    "false for any piece that is about accessing online/digital resources, access "
    "codes, companion websites or apps, libraries of videos/quizzes/self-assessment "
    "tools, instructor supplements, 'how to use this book', front-matter, copyright, "
    "ordering, or indexes. Only true subject knowledge becomes a note. If a whole "
    "section is such ancillary material, mark all of its pieces is_subject_content="
    "false."
    "\n\n" + _taxonomy_reference()
)

_FIGURE_SYSTEM = (
    "You describe and classify a figure from educational material. First decide "
    "whether it is a genuine content figure or just non-content imagery and set "
    "is_content accordingly: set is_content=false for publisher/brand logos, "
    "icons, buttons, decorative borders or backgrounds, headers/footers, "
    "navigation chrome, or pure typography — these should NOT become notes. Also "
    "set is_useful=false for illustration-only images — decorative photos, "
    "artwork/paintings, stock or mood imagery, chapter-opener pictures — that are "
    "neither a diagram/chart/schematic nor referred to by the surrounding text; "
    "keep is_useful=true for diagrams, charts, schematics, data figures, and any "
    "image the text explicitly relies on. For "
    "real content figures (diagrams, charts, photographs, micrographs, "
    "illustrations of the subject matter) set is_content=true, then assign "
    "figure-level knowledge codes and cognitive processes, list the concepts it "
    "depicts, and write concise searchable alt-text. Only emit a node/edge graph "
    "for genuine process diagrams (pathways, cycles, flows).\n\n"
    + _taxonomy_reference()
)


# --- production classifier (Gemini) ------------------------------------------

class GeminiClassifier:
    """Classifier backed by the Google Gen AI SDK (text + vision, structured)."""

    def __init__(self, config: Config, client=None):
        from google import genai  # lazy import so extraction works without the key
        self.config = config
        if client is not None:
            self.client = client
        else:
            api_key = os.environ.get("GEMINI_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "GEMINI_API_KEY is not set. Export it or pass --dry-run.")
            self.client = genai.Client(api_key=api_key)

    def _config(self, system: str, schema):
        from google.genai import types
        kwargs = dict(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=schema,
        )
        if self.config.thinking_budget is not None:
            kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_budget=self.config.thinking_budget)
        return types.GenerateContentConfig(**kwargs)

    def classify_section(self, section: Section, document_title: str) -> SectionClassification:
        if not section.text.strip():
            return SectionClassification()
        user = (
            f"Source: {document_title}\n"
            f"Section title: {section.title}\n"
            f"Pages: {section.page_start}-{section.page_end}\n\n"
            f"Section text:\n{section.text}"
        )
        resp = self.client.models.generate_content(
            model=self.config.model,
            contents=user,
            config=self._config(_SECTION_SYSTEM, _SectionModel),
        )
        out = resp.parsed
        if not isinstance(out, _SectionModel):
            return SectionClassification()
        return _to_section_classification(out)

    def classify_figure(self, figure: Figure, context: str) -> Optional[FigureClassification]:
        from google.genai import types
        if figure.image_bytes is None or not figure.significant:
            return None
        if not self.config.auto_alt_text and not self.config.l3_graph:
            return None
        prompt = (
            f"Figure id: {figure.figure_id}\n"
            f"Caption (extracted, may be empty): {figure.caption!r}\n"
            f"Context (nearby text): {context[:1500]}\n\n"
            "Classify and describe this figure."
        )
        image_part = types.Part.from_bytes(
            data=figure.image_bytes, mime_type=figure.image_media_type)
        resp = self.client.models.generate_content(
            model=self.config.model,
            contents=[prompt, image_part],
            config=self._config(_FIGURE_SYSTEM, _FigureModel),
        )
        out = resp.parsed
        if not isinstance(out, _FigureModel):
            return None
        return _to_figure_classification(out, fallback_caption=figure.caption,
                                         keep_graph=self.config.l3_graph)


# --- Gemini batch classifier (Batch Mode, ~50% cost) -------------------------

class GeminiBatchClassifier:
    """Whole-document classification via Gemini Batch Mode (inline requests).

    Inline batch responses are correlated to requests *by list position* (there
    is no custom-id field), so we keep a parallel `order` list mapping each
    request index back to its section/figure id.
    """

    def __init__(self, config: Config, client=None, poll_interval: float = 20.0,
                 timeout: float = 24 * 3600):
        from google import genai
        self.config = config
        self.poll_interval = poll_interval
        self.timeout = timeout
        if client is not None:
            self.client = client
        else:
            api_key = os.environ.get("GEMINI_API_KEY")
            if not api_key:
                raise RuntimeError("GEMINI_API_KEY is not set.")
            self.client = genai.Client(api_key=api_key)

    def _gen_config(self, system: str, schema) -> dict:
        cfg = {
            "system_instruction": {"parts": [{"text": system}]},
            "response_mime_type": "application/json",
            "response_schema": schema,
        }
        if self.config.thinking_budget is not None:
            cfg["thinking_config"] = {"thinking_budget": self.config.thinking_budget}
        return cfg

    def _section_req(self, section: Section, title: str) -> dict:
        user = (
            f"Source: {title}\n"
            f"Section title: {section.title}\n"
            f"Pages: {section.page_start}-{section.page_end}\n\n"
            f"Section text:\n{section.text}"
        )
        return {
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "config": self._gen_config(_SECTION_SYSTEM, _SectionModel),
        }

    def _figure_req(self, figure: Figure, context: str) -> dict:
        import base64
        b64 = base64.standard_b64encode(figure.image_bytes).decode("utf-8")
        prompt = (
            f"Figure id: {figure.figure_id}\n"
            f"Caption (extracted, may be empty): {figure.caption!r}\n"
            f"Context (nearby text): {context[:1500]}\n\n"
            "Classify and describe this figure."
        )
        return {
            "contents": [{"role": "user", "parts": [
                {"inline_data": {"mime_type": figure.image_media_type, "data": b64}},
                {"text": prompt},
            ]}],
            "config": self._gen_config(_FIGURE_SYSTEM, _FigureModel),
        }

    def classify_document(self, document, only_section_ids=None, only_figure_ids=None):
        src: list[dict] = []
        order: list[tuple[str, str]] = []   # (kind, id) parallel to src
        for s in document.sections:
            if not s.text.strip():
                continue
            if only_section_ids is not None and s.section_id not in only_section_ids:
                continue
            src.append(self._section_req(s, document.source_title))
            order.append(("sec", s.section_id))
        if self.config.auto_alt_text or self.config.l3_graph:
            for fig in document.figures:
                if not fig.significant or fig.image_bytes is None:
                    continue
                if only_figure_ids is not None and fig.figure_id not in only_figure_ids:
                    continue
                src.append(self._figure_req(fig, _doc_figure_context(document, fig)))
                order.append(("fig", fig.figure_id))

        sec_map: dict[str, SectionClassification] = {}
        fig_map: dict[str, FigureClassification] = {}
        if not src:
            return sec_map, fig_map

        job = self.client.batches.create(model=self.config.model, src=src)
        progress = BatchProgress(document.source_title, job.name)
        waited = 0.0
        while job.state.name not in ("JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED",
                                     "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED"):
            progress.poll(job.state.name)
            if waited >= self.timeout:
                raise TimeoutError(f"batch {job.name} did not finish within {self.timeout}s")
            time.sleep(self.poll_interval)
            waited += self.poll_interval
            job = self.client.batches.get(name=job.name)
        progress.done(job.state.name)

        if job.state.name != "JOB_STATE_SUCCEEDED":
            raise RuntimeError(f"Gemini batch {job.name} ended in {job.state.name}")

        responses = job.dest.inlined_responses or []
        for (kind, _id), inline in zip(order, responses):
            if getattr(inline, "response", None) is None:
                continue
            text = getattr(inline.response, "text", None)
            if not text:
                continue
            try:
                if kind == "sec":
                    sec_map[_id] = _to_section_classification(
                        _SectionModel.model_validate_json(text))
                else:
                    fig = document.figure(_id)
                    fig_map[_id] = _to_figure_classification(
                        _FigureModel.model_validate_json(text),
                        fallback_caption=fig.caption if fig else "",
                        keep_graph=self.config.l3_graph)
            except Exception:
                pass
        return sec_map, fig_map


# --- production classifier (Claude) ------------------------------------------

class AnthropicClassifier:
    """Classifier backed by the Claude API (text + vision, structured outputs)."""

    def __init__(self, config: Config, client=None):
        import anthropic  # lazy import so other backends don't require it
        self.config = config
        if client is not None:
            self.client = client
        else:
            # Accept either the SDK's native ANTHROPIC_API_KEY or CLAUDE_API_KEY.
            api_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "No Claude key found. Set ANTHROPIC_API_KEY or CLAUDE_API_KEY "
                    "(or pass --dry-run).")
            self.client = anthropic.Anthropic(api_key=api_key)

    def _common(self) -> dict:
        return {
            "model": self.config.model,
            "max_tokens": 8000,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self.config.effort},
        }

    def classify_section(self, section: Section, document_title: str) -> SectionClassification:
        if not section.text.strip():
            return SectionClassification()
        user = (
            f"Source: {document_title}\n"
            f"Section title: {section.title}\n"
            f"Pages: {section.page_start}-{section.page_end}\n\n"
            f"Section text:\n{section.text}"
        )
        resp = self.client.messages.parse(
            system=_SECTION_SYSTEM,
            messages=[{"role": "user", "content": user}],
            output_format=_SectionModel,
            **self._common(),
        )
        out = resp.parsed_output
        if not isinstance(out, _SectionModel):
            return SectionClassification()
        return _to_section_classification(out)

    def classify_figure(self, figure: Figure, context: str) -> Optional[FigureClassification]:
        import base64
        if figure.image_bytes is None or not figure.significant:
            return None
        if not self.config.auto_alt_text and not self.config.l3_graph:
            return None
        b64 = base64.standard_b64encode(figure.image_bytes).decode("utf-8")
        user_blocks = [
            {"type": "image", "source": {
                "type": "base64", "media_type": figure.image_media_type, "data": b64}},
            {"type": "text", "text": (
                f"Figure id: {figure.figure_id}\n"
                f"Caption (extracted, may be empty): {figure.caption!r}\n"
                f"Context (nearby text): {context[:1500]}\n\n"
                "Classify and describe this figure."
            )},
        ]
        resp = self.client.messages.parse(
            system=_FIGURE_SYSTEM,
            messages=[{"role": "user", "content": user_blocks}],
            output_format=_FigureModel,
            **self._common(),
        )
        out = resp.parsed_output
        if not isinstance(out, _FigureModel):
            return None
        return _to_figure_classification(out, fallback_caption=figure.caption,
                                         keep_graph=self.config.l3_graph)


# --- Claude batch classifier (Batches API, 50% cost) -------------------------

def _strictify(schema: dict) -> dict:
    """Make a Pydantic JSON schema acceptable to Anthropic structured outputs:
    every object gets additionalProperties=false and all its properties marked
    required (so the model always emits them). Recurses into $defs/items."""
    if isinstance(schema, dict):
        if schema.get("type") == "object" and "properties" in schema:
            schema["additionalProperties"] = False
            schema["required"] = list(schema["properties"].keys())
        for key in ("properties", "$defs"):
            for sub in schema.get(key, {}).values():
                _strictify(sub)
        if "items" in schema:
            _strictify(schema["items"])
        for sub in schema.get("anyOf", []):
            _strictify(sub)
    return schema


_SECTION_SCHEMA = _strictify(_SectionModel.model_json_schema())
_FIGURE_SCHEMA = _strictify(_FigureModel.model_json_schema())


class AnthropicBatchClassifier:
    """Whole-document classification via the Anthropic Batches API.

    Submits one batch holding a request per non-empty section and per
    significant figure (structured outputs via output_config.format), polls
    until it ends, and returns id->classification maps. ~50% cheaper than
    per-item calls; latency is minutes (max 24h) rather than seconds.
    """

    def __init__(self, config: Config, client=None, poll_interval: float = 20.0,
                 timeout: float = 24 * 3600):
        import anthropic
        self.config = config
        self.poll_interval = poll_interval
        self.timeout = timeout
        if client is not None:
            self.client = client
        else:
            api_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "No Claude key found. Set ANTHROPIC_API_KEY or CLAUDE_API_KEY.")
            self.client = anthropic.Anthropic(api_key=api_key)

    def _output_config(self, schema: dict) -> dict:
        return {"effort": self.config.effort,
                "format": {"type": "json_schema", "schema": schema}}

    def _section_request(self, custom_id: str, section: Section, title: str) -> dict:
        user = (
            f"Source: {title}\n"
            f"Section title: {section.title}\n"
            f"Pages: {section.page_start}-{section.page_end}\n\n"
            f"Section text:\n{section.text}"
        )
        return {
            "custom_id": custom_id,
            "params": {
                "model": self.config.model,
                "max_tokens": 8000,
                "system": _SECTION_SYSTEM,
                "messages": [{"role": "user", "content": user}],
                "output_config": self._output_config(_SECTION_SCHEMA),
            },
        }

    def _figure_request(self, custom_id: str, figure: Figure, context: str) -> dict:
        import base64
        b64 = base64.standard_b64encode(figure.image_bytes).decode("utf-8")
        content = [
            {"type": "image", "source": {
                "type": "base64", "media_type": figure.image_media_type, "data": b64}},
            {"type": "text", "text": (
                f"Figure id: {figure.figure_id}\n"
                f"Caption (extracted, may be empty): {figure.caption!r}\n"
                f"Context (nearby text): {context[:1500]}\n\n"
                "Classify and describe this figure."
            )},
        ]
        return {
            "custom_id": custom_id,
            "params": {
                "model": self.config.model,
                "max_tokens": 8000,
                "system": _FIGURE_SYSTEM,
                "messages": [{"role": "user", "content": content}],
                "output_config": self._output_config(_FIGURE_SCHEMA),
            },
        }

    def classify_document(self, document, only_section_ids=None, only_figure_ids=None):
        """Return (section_map, figure_map) keyed by section_id / figure_id.

        only_section_ids / only_figure_ids (sets) restrict the batch to those
        items — used by the pipeline to skip cache hits. None means all.
        """
        # Indexed custom_ids (the API requires ^[a-zA-Z0-9_-]{1,64}$, which rules
        # out colons and long slugs). Map each id back to the real section/figure.
        requests: list[dict] = []
        id_to_section: dict[str, str] = {}
        id_to_figure: dict[str, str] = {}
        for i, s in enumerate(
            s for s in document.sections
            if s.text.strip() and (only_section_ids is None or s.section_id in only_section_ids)
        ):
            cid = f"sec_{i}"
            id_to_section[cid] = s.section_id
            requests.append(self._section_request(cid, s, document.source_title))
        if self.config.auto_alt_text or self.config.l3_graph:
            j = 0
            for fig in document.figures:
                if fig.significant and fig.image_bytes is not None and (
                        only_figure_ids is None or fig.figure_id in only_figure_ids):
                    cid = f"fig_{j}"
                    id_to_figure[cid] = fig.figure_id
                    requests.append(self._figure_request(cid, fig, _doc_figure_context(document, fig)))
                    j += 1

        sec_map: dict[str, SectionClassification] = {}
        fig_map: dict[str, FigureClassification] = {}
        if not requests:
            return sec_map, fig_map

        batch = self.client.messages.batches.create(requests=requests)
        progress = BatchProgress(document.source_title, batch.id)

        waited = 0.0
        while True:
            batch = self.client.messages.batches.retrieve(batch.id)
            progress.poll(batch.processing_status)
            if batch.processing_status == "ended":
                progress.done("ended")
                break
            if waited >= self.timeout:
                raise TimeoutError(f"batch {batch.id} did not end within {self.timeout}s")
            time.sleep(self.poll_interval)
            waited += self.poll_interval

        for result in self.client.messages.batches.results(batch.id):
            cid = result.custom_id
            if result.result.type != "succeeded":
                continue
            text = _first_text(result.result.message)
            if text is None:
                continue
            if cid in id_to_section:
                try:
                    sec_map[id_to_section[cid]] = _to_section_classification(
                        _SectionModel.model_validate_json(text))
                except Exception:
                    pass
            elif cid in id_to_figure:
                fid = id_to_figure[cid]
                try:
                    m = _FigureModel.model_validate_json(text)
                    fig = document.figure(fid)
                    fig_map[fid] = _to_figure_classification(
                        m, fallback_caption=fig.caption if fig else "",
                        keep_graph=self.config.l3_graph)
                except Exception:
                    pass
        return sec_map, fig_map


def _first_text(message) -> Optional[str]:
    for block in message.content:
        if block.type == "text":
            return block.text
    return None


def _doc_figure_context(document, figure) -> str:
    for section in document.sections:
        if figure.figure_id in section.figure_ids:
            return f"{section.title}\n{section.text}"
    return ""


# --- heuristic stub (no API key) ---------------------------------------------

class HeuristicClassifier:
    """Deterministic placeholder. Lets the whole pipeline run end-to-end offline."""

    def classify_section(self, section: Section, document_title: str) -> SectionClassification:
        if not section.text.strip():
            return SectionClassification()
        return SectionClassification(
            pieces=[AtomicPiece(
                summary=section.title or "Section content",
                knowledge_code="AB",
                cognitive_process="Understanding",
                rationale="Heuristic stub: not model-classified.",
            )],
            topics=[],
        )

    def classify_figure(self, figure: Figure, context: str) -> Optional[FigureClassification]:
        if not figure.significant:
            return None
        return FigureClassification(
            diagram_kind="other",
            knowledge_codes=["BC"],
            cognitive_processes=["Understanding"],
            alt_text=figure.caption or "Figure (heuristic stub — not described).",
            caption=figure.caption,
            low_confidence=True,
        )


# --- factory ------------------------------------------------------------------

def make_classifier(config: Config, *, dry_run: bool = False, batch: bool = False):
    """Build the classifier for the configured backend.

    dry_run -> offline heuristic stub (no API calls, no key needed).
    backend 'gemini' -> GeminiClassifier, or GeminiBatchClassifier when batch=True
                        (Gemini Batch Mode, ~50% cost).
    backend 'claude' -> AnthropicClassifier, or AnthropicBatchClassifier when
                        batch=True (Batches API, ~50% cost).
    """
    if dry_run:
        return HeuristicClassifier()
    if config.backend == "gemini":
        return GeminiBatchClassifier(config) if batch else GeminiClassifier(config)
    if config.backend == "claude":
        return AnthropicBatchClassifier(config) if batch else AnthropicClassifier(config)
    raise ValueError(f"unknown backend: {config.backend!r}")


# --- IR conversion ------------------------------------------------------------

def _coerce(value: str, allowed: tuple[str, ...], default: str) -> str:
    return value if value in allowed else default


def _to_section_classification(m: _SectionModel) -> SectionClassification:
    pieces = [
        AtomicPiece(
            summary=p.summary.strip(),
            knowledge_code=_coerce(p.knowledge_code, _KNOWLEDGE_VALUES, "AB"),
            cognitive_process=_coerce(p.cognitive_process, _PROCESS_VALUES, "Understanding"),
            rationale=p.rationale.strip(),
            definitions=[d.strip() for d in p.definitions if d.strip()],
        )
        for p in m.pieces
        # Drop the book's ancillary/companion material (digital-resource guides,
        # quizzes/video listings, front-matter) so it never becomes a note.
        if p.is_subject_content
    ]
    # Section-level topics kept as the union of per-piece definitions (compat).
    topics: list[str] = []
    for piece in pieces:
        for d in piece.definitions:
            if d not in topics:
                topics.append(d)
    return SectionClassification(pieces=pieces, topics=topics)


def _to_figure_classification(m: _FigureModel, *, fallback_caption: str,
                              keep_graph: bool) -> FigureClassification:
    nodes, edges = [], []
    if keep_graph and m.is_process:
        nodes = [GraphNode(id=n.id, label=n.label) for n in m.nodes]
        edges = [GraphEdge(source=e.source, target=e.target, label=e.label) for e in m.edges]
    return FigureClassification(
        diagram_kind=_coerce(m.diagram_kind, _DIAGRAM_KINDS, "other"),
        knowledge_codes=[c for c in m.knowledge_codes if c in _KNOWLEDGE_VALUES],
        cognitive_processes=[c for c in m.cognitive_processes if c in _PROCESS_VALUES],
        depicts=[d.strip() for d in m.depicts if d.strip()],
        alt_text=m.alt_text.strip(),
        caption=(m.caption or fallback_caption).strip(),
        is_content=m.is_content,
        is_useful=m.is_useful,
        low_confidence=m.low_confidence,
        nodes=nodes, edges=edges,
    )
