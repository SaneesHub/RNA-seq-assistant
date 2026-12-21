"""Stateless bilingual routing. SQLite alone owns the execution cursor."""

import re
from typing import Any, TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph

from .policy import Plan

ROUTES = {
    "adaptive_qc": (r"\bqc\b|fastqc|multiqc|качеств|тримминг|read quality", "qc.review"),
    "post_de": (r"post.de|deseq|edger|обогащ|enrichment|дифференциальн|\bgsea\b", "de.import"),
    "self_healing": (
        r"ошиб|сбой|не хват|упал|crash|error|failed|out of memory|self.heal",
        "incident.diagnose",
    ),
    "smart_launch": (
        r"гипотез|найди|подбери|запусти|search|find|hypothesis|\bgeo\b|gse\d+",
        "catalog.search",
    ),
}


class Turn(TypedDict, total=False):
    query: str
    route: str
    steps: list[dict[str, Any]]


def classify(turn: Turn, /) -> Turn:
    hits = [k for k, (pattern, _) in ROUTES.items() if re.search(pattern, turn["query"], re.I)]
    if len(hits) != 1:
        raise ValueError("Clarify intent or specify one route")
    return {"route": hits[0]}


def propose(turn: Turn, /) -> Turn:
    steps = [{"action": ROUTES[turn["route"]][1], "args": {"query": turn["query"]}}]
    if turn["route"] == "smart_launch":
        steps.append({"action": "dataset.select", "args": {"dataset": "GSE66666"}})
    return {"steps": steps}


def route(query: str, dry: bool = False) -> Plan:
    """Plan one short graph turn without tool calls or a graph checkpoint."""
    graph = StateGraph(Turn)
    graph.add_node("classify", RunnableLambda(classify))
    graph.add_edge(START, "classify")
    for name in ROUTES:
        graph.add_node(name, RunnableLambda(propose))
        graph.add_edge(name, END)
    graph.add_conditional_edges("classify", lambda turn: turn["route"], list(ROUTES))
    result = graph.compile().invoke({"query": query})
    return Plan.model_validate(
        {
            "entry": result["route"],
            "steps": result["steps"],
            "mode": "dry-run" if dry else "supervised",
        }
    )
