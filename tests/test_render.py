from pathlib import Path

from sinapsi.config import Config, VaultLayout
from sinapsi.hubs import HubResolver
from sinapsi.models import AtomicPiece, Document
from sinapsi.render import Renderer, prettify


def _doc() -> Document:
    return Document(source_title="Klein_PPT_87558_CAP03", source_id="klein",
                    path=Path("x.pdf"), title="Il metabolismo cellulare")


def _pieces():
    return [
        AtomicPiece("La glicolisi", "CA", "Application", "why", definitions=["ATP", "Glucosio"]),
        AtomicPiece("Le fermentazioni", "BC", "Understanding", "why", definitions=["NADH"]),
        AtomicPiece("La respirazione", "BC", "Understanding", "why", definitions=["ATP"]),
    ]


def test_prettify():
    assert prettify("Klein_PPT_87558_CAP03") == "Klein PPT 87558 CAP03"


def test_topic_and_ring(tmp_path):
    cfg = Config(vault=VaultLayout(root=tmp_path))
    for d in cfg.vault.all_dirs():
        d.mkdir(parents=True, exist_ok=True)
    r = Renderer(cfg, HubResolver(cfg))
    doc = _doc()
    entries = r.assign_concept_names(_pieces())
    names = [n for n, _ in entries]

    # Topic note named by the real title, links every concept (anchor).
    assert r.render_topic(doc, entries)
    topic = (cfg.vault.topics_dir / "Il metabolismo cellulare.md").read_text()
    for n in names:
        assert f"[[{n}]]" in topic

    # Concept ring: each concept links the next, last wraps to first.
    n = len(entries)
    for i, (name, piece) in enumerate(entries):
        nxt = entries[(i + 1) % n][0]
        r.render_concept(doc, name, piece, nxt)
        body = (cfg.vault.concepts_dir / f"{name}.md").read_text()
        assert f"ring-next: '[[{nxt}]]'" in body or f"[[{nxt}]]" in body
        assert piece.knowledge_code in body            # plain Bloom code, no [[ ]]
        assert f"[[{piece.knowledge_code}]]" not in body

    # Concept referencing a definition created the Definition hub.
    assert (cfg.vault.definitions_dir / "ATP.md").exists()


def test_sources_dir_in_layout(tmp_path):
    cfg = Config(vault=VaultLayout(root=tmp_path))
    assert cfg.vault.sources_dir.name == "Sources"
    assert cfg.vault.sources_dir in cfg.vault.all_dirs()


def test_render_source(tmp_path):
    cfg = Config(vault=VaultLayout(root=tmp_path))
    for d in cfg.vault.all_dirs():
        d.mkdir(parents=True, exist_ok=True)
    r = Renderer(cfg, HubResolver(cfg))
    doc = Document(source_title="Book X", source_id="bookx",
                   path=Path("book.pdf"), title="Chapter A")

    assert r.render_source(doc, ["Chapter A", "Chapter B"])
    src = (cfg.vault.sources_dir / "Book X.md").read_text()
    assert "type: source" in src
    assert "graph-weight: 8.0" in src
    assert "- [[Chapter A]]" in src and "- [[Chapter B]]" in src
    assert "chapters-list:" in src
    assert "chapters: 2" in src


def test_topic_source_backlink(tmp_path):
    cfg = Config(vault=VaultLayout(root=tmp_path))
    for d in cfg.vault.all_dirs():
        d.mkdir(parents=True, exist_ok=True)
    r = Renderer(cfg, HubResolver(cfg))
    doc = _doc()
    entries = r.assign_concept_names(_pieces())

    # Book mode: a distinct Source hub yields a backlink + recoverable source-title.
    r.render_topic(doc, entries, source_link="Book X")
    topic = (cfg.vault.topics_dir / "Il metabolismo cellulare.md").read_text()
    assert "source: '[[Book X]]'" in topic
    assert "source-title: Klein_PPT_87558_CAP03" in topic

    # Collision guard: a source_link equal to the Topic's own name adds no
    # backlink (single-file mode — the lone Topic *is* the file node).
    (cfg.vault.topics_dir / "Il metabolismo cellulare.md").unlink()
    r2 = Renderer(cfg, HubResolver(cfg))
    r2.render_topic(doc, r2.assign_concept_names(_pieces()),
                    source_link=r2.topic_name(doc))
    topic2 = (cfg.vault.topics_dir / "Il metabolismo cellulare.md").read_text()
    assert "\nsource: " not in topic2
