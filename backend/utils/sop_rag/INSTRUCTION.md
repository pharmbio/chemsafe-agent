# SOP RAG

`sop_search` searches the guideline corpus. Two arms over the same passages, fused:
BM25 for exact words (a CAS number, *IDLH*), embeddings for meaning. The index is
prebuilt and ships in `persistence/memory/sop_documents/`; the app only reads it.

## What is on disk

```
persistence/memory/sop_documents/<mode>/
├── docstore/              parent passages, as text    - model-independent
├── bm25_corpus.pkl        the same parents, pickled   - model-independent
└── chroma_db_<model>/     vectors, one directory per embedding model
```

One directory per model is what lets a new index be built while the old one is still
serving, and what makes retiring the old one a directory delete. The OpenAI-era
`chroma_db/` was deleted once `chroma_db_bge-m3/` was verified.

Two modes were evaluated and both are kept. **`parent_child` is the one in production**
(`skills/sop_search/scripts/sop_search.py` hardcodes it): each passage is split into
~400-character children with 50 characters of overlap, a hit on a child returns its
whole parent passage, and `doc_id` on the child is what links the two. `basic` stores
one LLM-written summary per passage instead, and is kept for comparison.

Only the Chroma vectors depend on the embedding model. Everything else is text.

## Changing the embedding model

A vector means nothing to a model other than the one that produced it, so
`SOP_EMBEDDING_MODEL` in `app/config.py` is a re-index, not a restart:

```bash
python -m backend.utils.sop_rag.sop_reindex            # both modes
python -m backend.utils.sop_rag.sop_reindex --mode parent_child
python -m backend.utils.sop_rag.sop_reindex --dry-run  # say what it would do, write nothing
python -m backend.utils.sop_rag.sop_reindex --rebuild  # discard the target and start again
```

It **re-embeds the existing chunks**: it reads the child documents out of the collection
the previous model built — their text, their `doc_id`, their source filename are all
stored there next to the vectors — and sends them to the new model. The PDFs are never
re-read, so retrieval cannot shift for any reason other than the model, and the parent
docstore and BM25 corpus are not touched at all. It is resumable: a re-run embeds only
what the target collection is missing. Restart the app afterwards.

It finds its source by discovery, not by name: the newest directory holding a populated
collection that is not the one being written. So it keeps working as indexes come and
go, and a chain of model changes re-embeds from the most recent index. Keep the
superseded directory until the new one is verified and it is also a rollback — one
constant and a restart; delete it afterwards and the new index becomes the source for
whatever comes next.

Nothing mixes silently if the re-index is forgotten. The directory *and* the collection
name both carry the model id, so a model the index was not built with opens an empty
collection and `EnsembleSOPRetriever` stops with the command to run.

## Adding a guideline

There is no pipeline for this in the repository. The chunker that produced these
passages — PDF parsing, table and figure handling, summarisation — lived in an
`analysis/` folder that was never part of the app, and `sop_indexer.py` only copies its
output into place and rebuilds the BM25 corpus from it. Growing the corpus is a
separate job from re-embedding it.
