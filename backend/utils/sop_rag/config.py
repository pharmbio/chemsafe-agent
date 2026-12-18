'''Where the SOP index lives, and which embedding model it was built with.

Two arms, and only one of them cares about the model. BM25 scores the parent passages
by the words they share with the query, and the parents - the `docstore/` folders and
the pickled `bm25_corpus.pkl` - are plain text: they survived the move off OpenAI
untouched. The dense arm is vectors, and a vector only means something to the model
that produced it, so changing `SOP_EMBEDDING_MODEL` means re-embedding:

    python -m backend.utils.sop_rag.sop_reindex

Nothing mixes silently if that is forgotten. Both the Chroma *directory* and the
collection *name* carry the model id, so a model the index was not built with opens an
empty collection and `EnsembleSOPRetriever` stops with the command to run. Keeping the
old vectors in their own directory rather than as a second collection in one SQLite file
also means the previous index is still there to roll back to - set `SOP_EMBEDDING_MODEL`
in `app/config.py` back and restart.
'''

from __future__ import annotations

import re
from pathlib import Path

from app.config import MEMORY_ROOT, REPO_ROOT, SOP_EMBEDDING_MODEL

ID_KEY = "doc_id"

# Production data lives under MEMORY_ROOT (typically <repo>/persistence/memory).
MEMORY_DIR = MEMORY_ROOT
SOP_MEMORY_DIR = MEMORY_DIR / "sop_documents"

# Original PDFs (used only for indexing pipelines upstream).
SOP_DATA_DIR = REPO_ROOT / "analysis" / "rag_sop" / "SOPs"

# Source locations (read-only, used by the copy step in sop_indexer)

_ANALYSIS_ROOT = REPO_ROOT / "analysis" / "rag_sop"

# basic_rag sources
BASIC_SOURCE_CHROMA_DIR = _ANALYSIS_ROOT / "basic_rag" / "sop_documents" / "chroma_db"
BASIC_SOURCE_DOCSTORE_DIR = _ANALYSIS_ROOT / "basic_rag" / "sop_documents" / "docstore"

# parent_child winner: c400_o50. The embedding model that chunking was first evaluated
# with was `text-embedding-3-large`; the chunk geometry is a property of the corpus and
# did not change with the model.
PC_CHUNK_SIZE = 400
PC_CHUNK_OVERLAP = 50
PC_EMBEDDING_MODEL = LEGACY_PC_EMBEDDING_MODEL = "text-embedding-3-large"
PC_CHILD_COLLECTION = (
    f"sop_rag_{PC_EMBEDDING_MODEL}_c{PC_CHUNK_SIZE}_o{PC_CHUNK_OVERLAP}"
)
PC_SOURCE_CHROMA_DIR = (
    _ANALYSIS_ROOT
    / "parent_child_rag_investigation"
    / "sop_documents"
    / "chroma_db"
    / PC_EMBEDDING_MODEL
    / f"c{PC_CHUNK_SIZE}_o{PC_CHUNK_OVERLAP}"
)
PC_SOURCE_DOCSTORE_DIR = (
    _ANALYSIS_ROOT / "parent_child_rag_investigation" / "sop_documents" / "docstore"
)

# Local destinations (what the retriever actually reads)

MODES = ("basic", "parent_child")

EMBEDDING_MODEL = SOP_EMBEDDING_MODEL


def _slug(model: str) -> str:
    """A model id as a directory name: `Qwen/Qwen3-Embedding` -> `Qwen-Qwen3-Embedding`."""

    return re.sub(r"[^A-Za-z0-9._-]+", "-", model).strip("-") or "unnamed"


_SLUG = _slug(EMBEDDING_MODEL)


def _chroma_dir(mode: str) -> Path:
    """Where this embedding model's vectors for `mode` live, one directory per model."""

    return SOP_MEMORY_DIR / mode / f"chroma_db_{_SLUG}"


def chroma_dirs(mode: str) -> list[Path]:
    """Every Chroma directory present for `mode`, newest first.

    The re-indexer needs a source to re-embed from, and that source is whichever index
    already holds this mode's children - their text, their `doc_id` and their source
    filename are stored next to the vectors. Naming one fixed directory would tie the
    tool to the index that happened to exist when it was written, and break it the
    first time that one is deleted. So the directories are discovered: `chroma_db` from
    the OpenAI era if it is still there, and one `chroma_db_<model>` per model since.

    Parameters:
    ---------
    mode (str): `basic` or `parent_child`.

    Returns:
    ----------
    directories (list): the mode's Chroma directories, most recently written first.
    """

    root = SOP_MEMORY_DIR / mode
    if not root.is_dir():
        return []
    found = [
        path
        for path in root.iterdir()
        if path.is_dir() and path.name.startswith("chroma_db") and (path / "chroma.sqlite3").is_file()
    ]
    return sorted(found, key=lambda path: (path / "chroma.sqlite3").stat().st_mtime, reverse=True)


MODE_PATHS = {
    "basic": {
        "root": SOP_MEMORY_DIR / "basic",
        "chroma_dir": _chroma_dir("basic"),
        "docstore_dir": SOP_MEMORY_DIR / "basic" / "docstore",
        "bm25_corpus": SOP_MEMORY_DIR / "basic" / "bm25_corpus.pkl",
        "collection_name": f"sop_rag_{EMBEDDING_MODEL}",
        "embedding_model": EMBEDDING_MODEL,
        # MultiVectorRetriever; docstore is a bare LocalFileStore of JSON Documents.
        "retriever_kind": "multivector",
    },
    "parent_child": {
        "root": SOP_MEMORY_DIR / "parent_child",
        "chroma_dir": _chroma_dir("parent_child"),
        "docstore_dir": SOP_MEMORY_DIR / "parent_child" / "docstore",
        "bm25_corpus": SOP_MEMORY_DIR / "parent_child" / "bm25_corpus.pkl",
        "collection_name": f"sop_rag_{EMBEDDING_MODEL}_c{PC_CHUNK_SIZE}_o{PC_CHUNK_OVERLAP}",
        "embedding_model": EMBEDDING_MODEL,
        "chunk_size": PC_CHUNK_SIZE,
        "chunk_overlap": PC_CHUNK_OVERLAP,
        # ParentDocumentRetriever; docstore wrapped via create_kv_docstore().
        "retriever_kind": "parent_document",
    },
}

# EnsembleRetriever weights (sparse BM25 + dense Chroma) and BM25 hyperparams.
# rank_bm25 defaults: k1=1.5, b=0.75.
ENSEMBLE_CONFIG = {
    "bm25_weight": 0.4,
    "dense_weight": 0.6,
    "bm25_k1": 1.5,
    "bm25_b": 0.75,
    "rrf_c": 60,
}

RETRIEVAL_CONFIG = {
    "search_type": "similarity",
    "default_score_threshold": 0.3,
    # Initial candidates pulled from each arm (BM25 and dense) before fusion.
    "fetch_k": 20,
    # Final number of fused results returned to the caller.
    "max_results": 5,
}


def ensure_mode_directories(mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"Unknown mode '{mode}'. Choose one of {MODES}.")
    paths = MODE_PATHS[mode]
    for d in (SOP_MEMORY_DIR, paths["root"], paths["chroma_dir"], paths["docstore_dir"]):
        Path(d).mkdir(parents=True, exist_ok=True)
