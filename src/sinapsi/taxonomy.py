"""The Revised-Bloom knowledge dimension and cognitive-process axis.

Source: Anderson & Krathwohl 2001; Chen 2018.

This module is the single source of truth for the 22 seeded hubs:
4 knowledge categories + 12 leaf subcategories + 6 cognitive processes.

Stable codes (AA..DC, and A..D for categories) are the identifiers. They are
emitted into wikilinks and resolved by an Obsidian alias on each hub note, so
the human-readable part of a hub filename can be renamed without breaking
links. Cognitive processes have no code — their name is the stable identifier.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

# --- Knowledge dimension -----------------------------------------------------

KnowledgeCode = Literal[
    "AA", "AB",
    "BA", "BB", "BC",
    "CA", "CB", "CC",
    "DA", "DB", "DC",
]

CategoryCode = Literal["A", "B", "C", "D"]


@dataclass(frozen=True)
class Category:
    code: CategoryCode
    name: str
    definition: str


@dataclass(frozen=True)
class Leaf:
    code: str          # e.g. "AB"
    parent: CategoryCode
    name: str
    definition: str
    examples: tuple[str, ...] = field(default_factory=tuple)


CATEGORIES: dict[CategoryCode, Category] = {
    "A": Category(
        "A", "Factual",
        "The basic elements students must know to be acquainted with a "
        "discipline or solve problems in it — the vocabulary and discrete facts.",
    ),
    "B": Category(
        "B", "Conceptual",
        "The interrelationships among the basic elements within a larger "
        "structure that enable them to function together — classifications, "
        "principles, theories, models, and structures.",
    ),
    "C": Category(
        "C", "Procedural",
        "How to do something: methods of inquiry, skills, algorithms, "
        "techniques, and the criteria for deciding when to use them.",
    ),
    "D": Category(
        "D", "Metacognitive",
        "Knowledge of cognition in general as well as awareness and knowledge "
        "of one's own cognition.",
    ),
}

LEAVES: dict[str, Leaf] = {
    "AA": Leaf(
        "AA", "A", "Terminology",
        "Knowledge of specific verbal and nonverbal labels and symbols.",
        ("technical vocabulary", "symbols on a map", "the meaning of a term"),
    ),
    "AB": Leaf(
        "AB", "A", "Specific details & elements",
        "Knowledge of events, locations, people, dates, sources of "
        "information and the like — discrete, isolated bits of information.",
        ("a measured value", "a named structure", "a historical date"),
    ),
    "BA": Leaf(
        "BA", "B", "Category/classification",
        "Knowledge of categories, classes, divisions, and arrangements used "
        "in a discipline.",
        ("kingdoms of life", "rock types", "parts of speech"),
    ),
    "BB": Leaf(
        "BB", "B", "Principles & generalizations",
        "Knowledge of particular abstractions that summarize observations of "
        "phenomena — laws, principles, and generalizations.",
        ("law of conservation of energy", "supply and demand"),
    ),
    "BC": Leaf(
        "BC", "B", "Theory, model & structure",
        "Knowledge of theories, models, and structures that present a clear, "
        "rounded view of a complex phenomenon, problem, or subject matter.",
        ("the cell as a system", "an economic model", "a metabolic pathway"),
    ),
    "CA": Leaf(
        "CA", "C", "Discipline skills & algorithms",
        "Knowledge of subject-specific skills and the fixed sequence of steps "
        "that produce a determined result.",
        ("balancing an equation", "long division", "titration steps"),
    ),
    "CB": Leaf(
        "CB", "C", "Subject techniques & methods",
        "Knowledge of subject-specific techniques and methods — generally the "
        "result of consensus rather than a single right answer.",
        ("the scientific method", "a research methodology", "an interview technique"),
    ),
    "CC": Leaf(
        "CC", "C", "Identifying when to use a procedure",
        "Conditional knowledge of the criteria for deciding which procedure, "
        "technique, or method to apply in a given situation (the 'if').",
        ("when to use a t-test vs. chi-square", "when to apply a given formula"),
    ),
    "DA": Leaf(
        "DA", "D", "Strategic",
        "Knowledge of general strategies for learning, thinking, and problem "
        "solving.",
        ("chunking", "rehearsal", "means-ends analysis"),
    ),
    "DB": Leaf(
        "DB", "D", "Cognitive-task knowledge",
        "Knowledge about cognitive tasks, including when and why to use "
        "particular strategies depending on context.",
        ("knowing a task needs deep reading", "matching strategy to task demand"),
    ),
    "DC": Leaf(
        "DC", "D", "Self-knowledge",
        "Awareness of one's own knowledge, capabilities, strengths, and "
        "weaknesses relative to a task.",
        ("knowing one's gaps", "judging one's own confidence"),
    ),
}

# --- Cognitive-process axis (independent of the knowledge dimension) ---------

CognitiveProcess = Literal[
    "Memory", "Understanding", "Application", "Analysis", "Evaluation", "Creation",
]


@dataclass(frozen=True)
class Process:
    name: str
    definition: str


COGNITIVE_PROCESSES: dict[str, Process] = {
    "Memory": Process(
        "Memory", "Retrieving relevant knowledge from long-term memory "
        "(recognizing, recalling)."),
    "Understanding": Process(
        "Understanding", "Constructing meaning — interpreting, exemplifying, "
        "classifying, summarizing, inferring, comparing, explaining."),
    "Application": Process(
        "Application", "Carrying out or using a procedure in a given situation "
        "(executing, implementing)."),
    "Analysis": Process(
        "Analysis", "Breaking material into parts and determining how they "
        "relate (differentiating, organizing, attributing)."),
    "Evaluation": Process(
        "Evaluation", "Making judgments based on criteria and standards "
        "(checking, critiquing)."),
    "Creation": Process(
        "Creation", "Putting elements together into a coherent or functional "
        "whole (generating, planning, producing)."),
}

# Convenience collections ------------------------------------------------------

KNOWLEDGE_CODES: tuple[str, ...] = tuple(LEAVES.keys())
COGNITIVE_NAMES: tuple[str, ...] = tuple(COGNITIVE_PROCESSES.keys())


def category_of(code: str) -> CategoryCode:
    """Return the parent category code for a leaf code (e.g. 'AB' -> 'A')."""
    return LEAVES[code].parent
