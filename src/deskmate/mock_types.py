"""The kinds of practice interview the AI interviewer runs."""

from __future__ import annotations

# Each kind's name, and what its interviewer is told to cover.
MOCK_TYPES = {
    "concept": (
        "Concept interview",
        "Machine learning and NLP concepts. Questions that each need a clear two-minute spoken "
        "answer, with follow-ups on depth: the math, trade-offs and failure modes.",
    ),
    "coding": (
        "Coding interview",
        "Data structures and algorithms at big tech level. Ask the candidate to clarify, explain "
        "the approach, write the code in their answer and give the complexity. Ask about edge "
        "cases and trace the code on an example.",
    ),
    "design": (
        "ML system design",
        "One open machine learning system design problem, such as a retrieval or ranking system, "
        "an evaluation pipeline or serving an LLM. Push on requirements, data, modelling, "
        "evaluation, serving, monitoring and trade-offs.",
    ),
    "research": (
        "Research deep dive",
        "A research scientist or PhD interview. Go deep on one of the candidate's own projects or "
        "papers (their CV and notes are in the study folder), then on related work, weaknesses "
        "and what they would do next.",
    ),
}


def mock_name(kind: str) -> str:
    """The name of an interview's kind, such as "Concept interview"."""
    return MOCK_TYPES.get(kind, MOCK_TYPES["concept"])[0]
