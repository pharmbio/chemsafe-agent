from __future__ import annotations

import os
from typing import List

from backend.utils.sop_rag.sop_retriever import get_sop_retriever


def _format_sop_results(documents) -> str:
    """Format SOP documents for display.

    The source filename is what makes a retrieved passage citable, and the indexer
    stores it under `source`. This read `filename`, which no document carries, so every
    result was attributed to "Unknown" - a silent failure, because the passage itself
    was right and only its provenance was missing. `filename` is still accepted first in
    case a future indexer writes it.
    """

    result_lines: List[str] = []
    for idx, doc in enumerate(documents, start=1):
        metadata = getattr(doc, "metadata", None) or {}
        filename = metadata.get("filename") or metadata.get("source") or "Unknown"
        filename = os.path.basename(str(filename))

        result_lines.extend(
            [
                f"\n--- Document {idx} ---\n",
                f"Source: {filename}\n",
                f"Content: {getattr(doc, 'page_content', '')}\n",
            ]
        )

    return "".join(result_lines)


def sop_search(
    query: str,
    score_threshold: float = 0,
    max_results: int = 5,
) -> str:
    """Search SOP documents via the BM25 + dense ensemble retriever."""
    try:
        # Cached: building the ensemble reloads the BM25 corpus and Chroma.
        retriever = get_sop_retriever(
            mode='parent_child',
            score_threshold=score_threshold,
            max_results=max_results,
            fetch_k=50,
            fuse_func="combsum",
            bm25_b=0.3,
            bm25_k1=0.8,
            dense_weight=0.6,
            bm25_weight=0.4
        )
        documents = retriever.query(query)

        if not documents:
            return f"No SOP content found for query '{query}'."

        return _format_sop_results(documents)

    except Exception as exc:  # pragma: no cover - external service call
        return f"Error retrieving SOP content for '{query}': {exc}. Please try again."


__all__ = [
    "sop_search",
]
