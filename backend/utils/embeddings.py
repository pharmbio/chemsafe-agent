'''The embedding model, from the same Open LLM service as the chat models.

Its own module rather than a function in `chat_models.py`, because an embedding model
carries state that a chat model does not: the SOP index under
`persistence/memory/sop_documents/` is distributed with the app, and its vectors only
mean anything to the model that produced them. Changing `SOP_EMBEDDING_MODEL` is
therefore a re-index - `python -m backend.utils.sop_rag.sop_reindex` - not a restart.

Nothing mixes silently if that is forgotten. The Chroma collection name carries the
model id, so another model opens a collection that does not exist, and the retriever
stops on an empty one with that message rather than returning nonsense.

`check_embedding_ctx_length=False` is what makes this endpoint work at all. Left on,
langchain-openai tokenises each input with tiktoken and sends arrays of token ids rather
than strings, having guessed an encoding for a model tiktoken has never heard of; the
server then has integers where it expects text. The children being embedded are ~400
characters against bge-m3's 8192-token window, so nothing here needs client-side
chunking anyway.
'''

from __future__ import annotations

from langchain_openai import OpenAIEmbeddings

from app.config import OPENLLM_API_KEY, OPENLLM_BASE_URL


def build_embeddings(model_name: str) -> OpenAIEmbeddings:
    '''An embedding model on the Open LLM service.

    Parameters:
    ---------
    model_name (str): the served embedding model id, from `app/config.py`.

    Returns:
    ----------
    embeddings (OpenAIEmbeddings): the configured embedding model.
    '''

    if not OPENLLM_API_KEY:
        raise RuntimeError("OPENLLM_API_KEY is not set; put it in .env before starting the app.")
    return OpenAIEmbeddings(
        model=model_name,
        api_key=OPENLLM_API_KEY,
        base_url=OPENLLM_BASE_URL,
        check_embedding_ctx_length=False,
    )
