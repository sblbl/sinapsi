"""Sinapsi — PDF to Obsidian knowledge-vault pipeline.

Pipeline stages (see pipeline.py):
  ingest & inventory -> segment -> extract figures -> classify ->
  resolve hubs -> render -> idempotent write.

The extraction layer (extract.py) and the classification layer (classify.py)
are deliberately decoupled through the intermediate representation in
models.py, so the classifier can be swapped or tested in isolation.
"""

__version__ = "0.1.0"
