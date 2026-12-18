'''Re-embed the SOP index with the configured embedding model.

    python -m backend.utils.sop_rag.sop_reindex            # both modes
    python -m backend.utils.sop_rag.sop_reindex --mode parent_child
    python -m backend.utils.sop_rag.sop_reindex --dry-run  # say what it would do
    python -m backend.utils.sop_rag.sop_reindex --rebuild  # discard and start again

**It re-embeds; it does not re-read the PDFs.** That is the whole point, and it is what
makes a model change cheap and exact rather than a day's work with a different answer at
the end. The chunks themselves - which passage, split where, carrying which `doc_id` and
source filename - are a property of the corpus and of the chunking, not of the embedding
model, and they are already stored in Chroma next to the vectors they produced. So this
reads the child documents out of whichever index already holds them - discovered, not
named, so the tool keeps working as indexes come and go - sends their text to the new
model, and writes the results to a collection of its own. Retrieval
cannot shift for any reason other than the model, because nothing else about the index
is touched: same children, same `doc_id` links, same parent docstore, same BM25 corpus.

What it does not do is add a document. There is no PDF-parsing pipeline in this
repository - the one that produced these chunks lived in an `analysis/` folder that was
never part of the app - so a new guideline still has to be chunked there and copied in
with `sop_indexer.py`. Re-embedding what exists is a separate job from growing the
corpus, and this is the first of the two.

Cost and time, measured against the live service: the parent_child corpus is ~48k
children and takes about ten minutes; `basic` is ~6k and takes about a minute. Both are
resumable - a re-run adds only the children the new collection is missing - so an
interrupted run is picked up rather than started again.
'''

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

import chromadb
from chromadb.config import Settings

from app.config import logger
from backend.utils.embeddings import build_embeddings
from backend.utils.sop_rag.config import (
    EMBEDDING_MODEL,
    ID_KEY,
    MODE_PATHS,
    MODES,
    chroma_dirs,
)

# How many children are read, embedded and written at a time. 256 keeps one request
# comfortably inside bge-m3's batch limits while making the per-request overhead small;
# the children are ~400 characters, so a batch is well under the 8192-token window.
BATCH_SIZE = 256

# How many rows are read out of Chroma at once. Not a tuning knob: an unpaged `get()`
# over the 48k-child collection binds one SQL variable per row and SQLite refuses it
# ("too many SQL variables"), so the whole-collection read has to be paged.
READ_PAGE = 2000


def _client(path, *, create: bool) -> chromadb.ClientAPI:
    '''A Chroma client on a persistent directory.

    Parameters:
    ---------
    path (Path): the chroma_db directory.
    create (boolean): whether to make the directory when it is not there.

    Returns:
    ----------
    client (ClientAPI): the client.
    '''

    if create:
        path.mkdir(parents=True, exist_ok=True)
    elif not path.exists():
        raise FileNotFoundError(f"No Chroma directory at {path}.")
    return chromadb.PersistentClient(path=str(path), settings=Settings(anonymized_telemetry=False))


def _target_count(directory: Path, collection: str) -> int:
    '''How many children the target collection already holds, 0 when it is not there yet.

    Read from SQLite rather than through a client, so that asking the question does not
    create the directory or register a Chroma system for it.

    Parameters:
    ---------
    directory (Path): the target chroma_db directory.
    collection (str): the target collection name.

    Returns:
    ----------
    rows (int): the number of embeddings stored, or 0.
    '''

    database = directory / "chroma.sqlite3"
    if not database.is_file():
        return 0
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        return connection.execute(
            "SELECT count(*) FROM embeddings e "
            "JOIN segments s ON e.segment_id = s.id "
            "JOIN collections c ON s.collection = c.id WHERE c.name = ?",
            (collection,),
        ).fetchone()[0]
    except sqlite3.DatabaseError:
        return 0
    finally:
        connection.close()


def _find_source(mode: str, target: str) -> Optional[Tuple[Path, str, int]]:
    '''The index to re-embed from: any populated collection that is not the target.

    Discovered rather than named, so the tool keeps working as indexes come and go. The
    directories are tried newest first, so a chain of model changes re-embeds from the
    most recent index rather than from whichever one happens to still be on disk. The
    collection table is read straight from SQLite, because opening a Chroma client just
    to ask what is inside would register a system for every directory it looked at.

    Parameters:
    ---------
    mode (str): `basic` or `parent_child`.
    target (str): the collection being written, which cannot also be the source.

    Returns:
    ----------
    source (tuple | None): `(directory, collection_name, rows)`, or None if there is none.
    '''

    for directory in chroma_dirs(mode):
        connection = sqlite3.connect(f"file:{directory / 'chroma.sqlite3'}?mode=ro", uri=True)
        try:
            rows = connection.execute(
                "SELECT c.name, count(*) FROM embeddings e "
                "JOIN segments s ON e.segment_id = s.id "
                "JOIN collections c ON s.collection = c.id "
                "GROUP BY c.name ORDER BY count(*) DESC"
            ).fetchall()
        except sqlite3.DatabaseError:
            continue
        finally:
            connection.close()
        for name, count in rows:
            if name != target and count:
                return directory, name, count
    return None


def _read_children(mode: str, target: str) -> Tuple[List[str], List[str], List[Dict], str]:
    '''Every child document of `mode`, from whichever index already holds them.

    Parameters:
    ---------
    mode (str): `basic` or `parent_child`.
    target (str): the collection being written.

    Returns:
    ----------
    children (tuple): `(ids, documents, metadatas, description)`.
    '''

    source = _find_source(mode, target)
    if source is None:
        raise SystemExit(
            f"No index to re-embed from for mode '{mode}'. This tool re-embeds the chunks "
            f"an existing index holds; it does not build one from the PDFs. Looked in "
            f"{MODE_PATHS[mode]['root']} for a Chroma directory with a populated collection."
        )
    directory, collection_name, _count = source
    client = _client(directory, create=False)
    try:
        collection = client.get_collection(collection_name)
    except Exception as error:
        raise SystemExit(
            f"Cannot read '{collection_name}' in {directory}: {error}"
        ) from error

    ids, documents, metadatas = _get_paged(collection, ["documents", "metadatas"])
    description = f"'{collection_name}' in {directory.name}"
    if not ids:
        raise SystemExit(f"The existing index for mode '{mode}' is empty; nothing to re-embed.")

    missing = sum(1 for metadata in metadatas if not metadata.get(ID_KEY))
    if missing:
        # Without doc_id a child cannot be traced back to its parent passage, which is
        # the whole retrieval contract: a hit on a chunk returns the passage around it.
        raise SystemExit(
            f"{missing} of {len(ids)} children in mode '{mode}' carry no '{ID_KEY}'. "
            "Re-embedding them would produce hits that resolve to nothing."
        )
    return ids, documents, metadatas, description


def _get_paged(collection, include: List[str]) -> Tuple[List[str], List[str], List[Dict]]:
    '''Read a whole Chroma collection a page at a time.

    Parameters:
    ---------
    collection (Collection): the collection to read.
    include (list): which columns to fetch, as Chroma names them.

    Returns:
    ----------
    rows (tuple): parallel lists of `(ids, documents, metadatas)`; the last two are
        empty when they were not asked for.
    '''

    ids: List[str] = []
    documents: List[str] = []
    metadatas: List[Dict] = []
    offset = 0
    while True:
        page = collection.get(include=include, limit=READ_PAGE, offset=offset)
        page_ids = list(page.get("ids") or [])
        if not page_ids:
            break
        ids.extend(page_ids)
        documents.extend(page.get("documents") or [])
        metadatas.extend(dict(metadata or {}) for metadata in (page.get("metadatas") or []))
        offset += len(page_ids)
    return ids, documents, metadatas


def _batched(items: Sequence, size: int) -> Iterator[Sequence]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def reindex_mode(mode: str, *, rebuild: bool = False, dry_run: bool = False) -> int:
    '''Re-embed one mode's children with the configured model.

    Parameters:
    ---------
    mode (str): `basic` or `parent_child`.
    rebuild (boolean): drop the target collection first instead of resuming into it.
    dry_run (boolean): report what would happen and write nothing.

    Returns:
    ----------
    written (int): how many children were embedded and stored.
    '''

    if mode not in MODES:
        raise ValueError(f"Unknown mode '{mode}'. Choose one of {MODES}.")
    paths = MODE_PATHS[mode]
    target_name = paths["collection_name"]

    print(f"\n[{mode}] -> '{target_name}' ({EMBEDDING_MODEL}) in {paths['chroma_dir']}")

    # Asked before a source is looked for, so that a finished index needs no second one
    # to confirm it. Once the index this was re-embedded from has been deleted - which
    # is the point of deleting it - the target is the only collection left, and a re-run
    # should say so rather than complain that there is nothing to read.
    done = _target_count(paths["chroma_dir"], target_name)
    if done and not rebuild and _find_source(mode, target_name) is None:
        print(f"      already complete ({done} children); no other index to re-embed from")
        return 0

    ids, documents, metadatas, source = _read_children(mode, target_name)
    print(f"      source: {len(ids)} children in {source}")

    if dry_run:
        print(f"      would embed {max(len(ids) - done, 0)} children ({done} already present)")
        return 0

    client = _client(paths["chroma_dir"], create=True)
    if rebuild:
        try:
            client.delete_collection(target_name)
            print(f"      dropped the existing '{target_name}'")
        except Exception:
            pass

    collection = client.get_or_create_collection(
        target_name, metadata={"embedding_model": EMBEDDING_MODEL, "source_mode": mode}
    )
    # Resumable: a re-run after an interruption embeds only what is missing, so a
    # ten-minute job that died at minute nine costs a minute, not ten.
    present = set(_get_paged(collection, [])[0])
    pending = [index for index, key in enumerate(ids) if key not in present]
    if not pending:
        print(f"      already complete ({len(present)} children); nothing to do")
        return 0
    if present:
        print(f"      resuming: {len(present)} present, {len(pending)} to go")

    embeddings = build_embeddings(EMBEDDING_MODEL)
    written = 0
    for batch in _batched(pending, BATCH_SIZE):
        texts = [documents[index] or "" for index in batch]
        vectors = embeddings.embed_documents(texts)
        collection.add(
            ids=[ids[index] for index in batch],
            documents=texts,
            metadatas=[metadatas[index] for index in batch],
            embeddings=vectors,
        )
        written += len(batch)
        print(f"      {written}/{len(pending)}", end="\r", flush=True)
    print(f"      {written}/{len(pending)} embedded      ")

    count = collection.count()
    if count != len(ids):
        logger.warning(
            "Mode '%s' holds %d children but the previous index had %d.", mode, count, len(ids)
        )
    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Re-embed the SOP index with SOP_EMBEDDING_MODEL from app/config.py. "
            "The parent docstore and the BM25 corpus are untouched: only the dense arm "
            "depends on the embedding model."
        )
    )
    parser.add_argument("--mode", choices=[*MODES, "all"], default="all")
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Drop the target collection first instead of resuming into it.",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Report what would happen and write nothing."
    )
    args = parser.parse_args(argv)

    print(f"Embedding model: {EMBEDDING_MODEL}")
    total = 0
    for mode in MODES if args.mode == "all" else (args.mode,):
        total += reindex_mode(mode, rebuild=args.rebuild, dry_run=args.dry_run)

    print(f"\n=== Done: {total} children embedded ===")
    if total and not args.dry_run:
        print("Restart the app to pick the new index up.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
