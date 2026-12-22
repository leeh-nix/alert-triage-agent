"""Find the runbook sections closest in meaning to a query (docs/PLAN.md §9).

Where the index lives:

* By default inside this process: Qdrant's client has an in-memory mode, and 15
  runbooks take a moment to embed. No Docker, no ingest step, never out of date.
* With ``QDRANT_URL`` set, on a Qdrant server that ``netops-runbooks ingest``
  has filled. Same client, same calls.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Sequence
from typing import TYPE_CHECKING

from netops.rag.ingest import COLLECTION, Chunk, Embedder, index_chunks, load_chunks
from netops.tools.schemas import RunbookChunk

if TYPE_CHECKING:
    from qdrant_client import QdrantClient

EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"  # small (90 MB), fast on a CPU, 384 numbers per text


class SentenceTransformerEmbedder:
    def __init__(self, model: str = EMBEDDING_MODEL):
        # Imported here: it pulls in PyTorch, which takes seconds, and only a
        # process that really searches should pay for that.
        from sentence_transformers import SentenceTransformer
        from transformers.utils import logging as transformers_logging

        # Their download and request logs would land in the middle of the triage output.
        transformers_logging.disable_progress_bar()
        for name in ("httpx", "httpx2", "sentence_transformers", "huggingface_hub"):
            logging.getLogger(name).setLevel(logging.ERROR)
        self._model = SentenceTransformer(model)
        self.dimension = len(self.embed(["size"])[0])

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return self._model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False).tolist()


class RunbookIndex:
    def __init__(self, client: QdrantClient, embedder: Embedder):
        self._client, self._embedder = client, embedder

    def search(self, query: str, k: int) -> list[RunbookChunk]:
        if not self._client.collection_exists(COLLECTION):
            raise RuntimeError("the Qdrant server has no runbooks yet; run: netops-runbooks ingest")
        [vector] = self._embedder.embed([query])
        hits = self._client.query_points(COLLECTION, query=vector, limit=k, with_payload=True).points
        return [RunbookChunk(source=h.payload["source"], heading=h.payload["heading"],
                             text=h.payload["text"], score=round(h.score, 3)) for h in hits]


def build_local_index(embedder: Embedder, chunks: Sequence[Chunk] | None = None) -> RunbookIndex:
    """Embed the runbooks into an in-memory Qdrant."""
    from qdrant_client import QdrantClient

    client = QdrantClient(":memory:")
    index_chunks(client, embedder, load_chunks() if chunks is None else chunks)
    return RunbookIndex(client, embedder)


_index: RunbookIndex | None = None
_lock = threading.Lock()


def open_index() -> RunbookIndex:
    """The index for this process, built on first use.

    The lock is there because the MCP server runs tools in worker threads: two
    searches at once would otherwise both load the model.
    """
    global _index
    with _lock:
        if _index is None:
            embedder = SentenceTransformerEmbedder()
            url = os.environ.get("QDRANT_URL")
            if url:
                from qdrant_client import QdrantClient
                _index = RunbookIndex(QdrantClient(url=url), embedder)
            else:
                _index = build_local_index(embedder)
        return _index
