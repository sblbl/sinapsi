"""Command-line interface.

  sinapsi seed   --vault PATH
  sinapsi ingest --vault PATH PDF [PDF ...] [--chapter NAME] [--dry-run]
                 [--no-alt-text] [--no-graph] [--granularity section|piece]
                 [--model ID] [--effort low|medium|high|max]

`ingest` uses the Gemini classifier by default (needs GEMINI_API_KEY).
`--dry-run` swaps in the offline heuristic classifier so the full pipeline runs
end-to-end without any API calls.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .config import Config, DEFAULT_MODELS, VaultLayout
from .pipeline import ensure_vault, run
from .seed import seed_taxonomy


def _load_dotenv(path: Path = Path(".env")) -> None:
    """Load KEY=VALUE lines from a .env file into os.environ (no overwrite).

    Lightweight, dependency-free. Only sets variables not already present, so
    the real environment always wins over the file.
    """
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _build_config(args) -> Config:
    # Use getattr defaults: not every subcommand (e.g. `connect`) defines the
    # classifier flags.
    backend = getattr(args, "backend", "gemini")
    model = getattr(args, "model", None) or DEFAULT_MODELS[backend]
    return Config(
        vault=VaultLayout(root=Path(getattr(args, "vault", "."))),
        backend=backend,
        model=model,
        effort=getattr(args, "effort", "high"),
        granularity=getattr(args, "granularity", "section"),
        group_slides=not getattr(args, "no_group", False),
        auto_alt_text=not getattr(args, "no_alt_text", False),
        l3_graph=not getattr(args, "no_graph", False),
        use_cache=not getattr(args, "no_cache", False),
        extract_figures=not getattr(args, "no_figures", False),
        max_chapters=getattr(args, "max_chapters", None),
    )


def _list_batches(backend: str, limit: int) -> int:
    """Print the most recent batch jobs and their states for a backend.

    Read-only — safe to run in a second terminal while a `--batch` ingest is
    polling. Mirrors what the in-run BatchProgress reports, for jobs you can't
    see the live output of.
    """
    if backend == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            print("GEMINI_API_KEY is not set.", file=sys.stderr)
            return 1
        from google import genai
        client = genai.Client(api_key=api_key)
        rows = []
        for b in client.batches.list():
            rows.append((b.state.name, b.name, str(getattr(b, "create_time", "") or "")))
            if len(rows) >= limit:
                break
    else:
        api_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_API_KEY")
        if not api_key:
            print("ANTHROPIC_API_KEY / CLAUDE_API_KEY is not set.", file=sys.stderr)
            return 1
        import anthropic
        client = anthropic.Anthropic(api_key=api_key)
        rows = []
        for b in client.messages.batches.list(limit=limit):
            rows.append((b.processing_status, b.id, str(getattr(b, "created_at", "") or "")))

    if not rows:
        print("(no batch jobs found)")
        return 0
    width = max(len(state) for state, _, _ in rows)
    for state, ident, created in rows:
        print(f"{state:<{width}}  {ident}  {created}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sinapsi", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_common(p):
        p.add_argument("--vault", default="./sinapsi",
                       help="path to the Obsidian vault root (default: ./sinapsi)")
        p.add_argument("--backend", default="gemini", choices=["gemini", "claude"],
                       help="classifier backend (gemini=GEMINI_API_KEY, claude=ANTHROPIC_API_KEY)")
        p.add_argument("--model", default=None,
                       help="override model id (default: per-backend)")
        p.add_argument("--effort", default="high",
                       choices=["low", "medium", "high", "max"],
                       help="Claude effort level (ignored by Gemini)")
        p.add_argument("--granularity", default="section",
                       choices=["section", "piece"])
        p.add_argument("--no-group", action="store_true",
                       help="keep one content note per slide (skip topical grouping)")
        p.add_argument("--no-alt-text", action="store_true",
                       help="skip vision alt-text generation for figures")
        p.add_argument("--no-graph", action="store_true",
                       help="skip L3 structured process-graph extraction")

    p_seed = sub.add_parser("seed", help="seed the 22 taxonomy hubs")
    add_common(p_seed)

    p_ing = sub.add_parser("ingest", help="ingest one or more PDFs")
    add_common(p_ing)
    p_ing.add_argument("pdfs", nargs="+", type=Path)
    p_pre = sub.add_parser("preprocess", help="clean + structure a PDF (title/author/chapters/chunks)")
    p_pre.add_argument("pdf", type=Path)
    p_pre.add_argument("--backend", default="gemini", choices=["gemini", "claude"])
    p_pre.add_argument("--lite-model", default=None, help="override the lite refine model")
    p_pre.add_argument("--no-refine", action="store_true", help="pure-Python only (no LLM)")
    p_pre.add_argument("--json", type=Path, default=None, help="write the full result as JSON here")

    p_batch = sub.add_parser("batches",
                             help="list recent batch jobs and their states (inspect a running --batch ingest)")
    p_batch.add_argument("--backend", default="gemini", choices=["gemini", "claude"])
    p_batch.add_argument("--limit", type=int, default=10, help="max jobs to show")

    p_srcs = sub.add_parser("sources", help="list every ingested source in the vault")
    p_srcs.add_argument("--vault", default="./sinapsi",
                        help="path to the Obsidian vault root (default: ./sinapsi)")

    p_del = sub.add_parser("delete-source",
                           help="delete all notes produced by one source (Topics, Concepts, "
                                "Figures + images; Definitions are shared and kept)")
    p_del.add_argument("source", help="source name, title, or PDF filename (see `sources`)")
    p_del.add_argument("--vault", default="./sinapsi",
                       help="path to the Obsidian vault root (default: ./sinapsi)")
    p_del.add_argument("--apply", action="store_true",
                       help="actually delete (default: dry run — just list what would go)")

    p_conn = sub.add_parser("connect", help="add semantic related: links via embeddings")
    p_conn.add_argument("--vault", default="./sinapsi",
                        help="path to the Obsidian vault root (default: ./sinapsi)")
    p_conn.add_argument("--scope", default="topics,definitions",
                        help="comma list of: topics, definitions, concepts, figures")
    p_conn.add_argument("--threshold", type=float, default=0.80,
                        help="minimum cosine similarity for a link")
    p_conn.add_argument("--top-k", type=int, default=6,
                        help="max related links per note")

    p_ing.add_argument("--chapter", default="")
    p_ing.add_argument("--dry-run", action="store_true",
                       help="use the offline heuristic classifier (no API calls)")
    p_ing.add_argument("--batch", action="store_true",
                       help="classify via the backend's batch API (~50%% cost, minutes of latency)")
    p_ing.add_argument("--no-cache", action="store_true",
                       help="bypass the content-hash classification cache (always re-call the model)")
    p_ing.add_argument("--no-figures", action="store_true",
                       help="skip figure extraction/classification (cheaper, faster book runs)")
    p_ing.add_argument("--max-chapters", type=int, default=None,
                       help="cap chapters processed (book testing; e.g. --max-chapters 2)")

    args = parser.parse_args(argv)
    _load_dotenv()
    config = _build_config(args)

    if args.cmd == "seed":
        ensure_vault(config)
        written = seed_taxonomy(config)
        print(f"Seeded {len(written)} taxonomy hubs in {config.vault.taxonomy_dir}")
        return 0

    if args.cmd == "ingest":
        from .classify import make_classifier
        classifier = make_classifier(config, dry_run=args.dry_run, batch=args.batch)
        for pdf in args.pdfs:
            if not pdf.exists():
                print(f"skip (not found): {pdf}", file=sys.stderr)
                continue
            report = run(pdf, config, classifier, chapter=args.chapter)
            print(report.summary())
            print()
        return 0

    if args.cmd == "preprocess":
        from . import preprocess
        from .config import DEFAULT_LITE_MODELS
        cfg = Config(vault=VaultLayout(root=Path(".")), backend=args.backend,
                     lite_model=args.lite_model or DEFAULT_LITE_MODELS[args.backend])
        result = preprocess.preprocess(args.pdf, config=cfg, refine=not args.no_refine)
        print(result.summary())
        if args.json:
            import json
            from dataclasses import asdict
            args.json.write_text(json.dumps(asdict(result), ensure_ascii=False, indent=2),
                                 encoding="utf-8")
            print(f"\nwrote {args.json}")
        return 0

    if args.cmd == "batches":
        return _list_batches(args.backend, args.limit)

    if args.cmd == "sources":
        from .vaultops import list_sources
        sources = list_sources(config)
        if not sources:
            print("(no sources found)")
            return 0
        width = max(len(s.title) for s in sources)
        for s in sources:
            print(f"{s.title:<{width}}  {s.chapters:>3} ch  {s.source_file}")
        print(f"\n{len(sources)} source(s). Delete one with: "
              f"sinapsi delete-source \"<name>\"")
        return 0

    if args.cmd == "delete-source":
        from .vaultops import delete_source
        try:
            plan = delete_source(config, args.source, apply=args.apply)
        except LookupError as e:
            print(str(e), file=sys.stderr)
            return 1
        verb = "Deleted" if args.apply else "Would delete"
        print(f"{verb} for source '{plan.source.stem}':")
        print(f"  1 source · {len(plan.topics)} topics · {len(plan.concepts)} concepts · "
              f"{len(plan.figures)} figures · {len(plan.attachments)} images")
        for f in plan.all_files:
            print(f"  - {f.relative_to(config.vault.root)}")
        if not args.apply:
            print("\n(dry run — pass --apply to delete)")
        return 0

    if args.cmd == "connect":
        from .connect import SemanticLinker
        scopes = [s.strip() for s in args.scope.split(",") if s.strip()]
        linker = SemanticLinker(config)
        report = linker.run(scopes, threshold=args.threshold, top_k=args.top_k)
        print(report.summary())
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
