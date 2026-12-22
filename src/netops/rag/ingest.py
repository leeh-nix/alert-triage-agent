"""Turn ``data/runbooks/*.md`` into chunks and store them in Qdrant (docs/PLAN.md §9).

**One chunk per ``##`` heading.** The runbooks are written so that a section
answers one question ("how do I confirm it?"), so a section is what a search
should return. Cutting every N characters would split numbered steps in two.
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from qdrant_client import QdrantClient

COLLECTION = "runbooks"
# The repository's data/runbooks (this file is src/netops/rag/ingest.py), so it
# is found from any working directory with an editable install.
RUNBOOK_DIR = Path(os.environ.get("NETOPS_RUNBOOKS") or Path(__file__).parents[3] / "data" / "runbooks")


class Embedder(Protocol):
    """Texts in, one vector each out. Similar meaning should give similar vectors."""

    dimension: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class Chunk:
    source: str   # file name
    title: str    # the runbook's # heading
    heading: str  # the section's ## heading
    text: str

    @property
    def embedding_text(self) -> str:
        """What gets embedded. The title is added because every runbook has a section called "Act"."""
        return f"{self.title}. {self.heading}\n{self.text}"


def chunk_markdown(source: str, markdown: str) -> list[Chunk]:
    """Split one runbook at its ``##`` headings. Text before the first one is not indexed."""
    title = re.search(r"^# (.+)$", markdown, re.MULTILINE)
    # Splitting on a pattern with a group keeps the headings:
    # [before, heading 1, body 1, heading 2, body 2, ...]
    parts = re.split(r"^## (.+)$", markdown, flags=re.MULTILINE)
    return [Chunk(source, title.group(1).strip() if title else source, heading.strip(), body.strip())
            for heading, body in zip(parts[1::2], parts[2::2]) if body.strip()]


def load_chunks(directory: Path = RUNBOOK_DIR) -> list[Chunk]:
    chunks = [c for path in sorted(directory.glob("*.md"))
              for c in chunk_markdown(path.name, path.read_text(encoding="utf-8"))]
    if not chunks:
        raise FileNotFoundError(f"no runbooks in {directory}")
    return chunks


def index_chunks(client: QdrantClient, embedder: Embedder, chunks: Sequence[Chunk]) -> int:
    """Replace the collection with these chunks, so a deleted runbook does not linger."""
    from qdrant_client import models

    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)
    client.create_collection(COLLECTION, vectors_config=models.VectorParams(
        size=embedder.dimension, distance=models.Distance.COSINE))
    vectors = embedder.embed([c.embedding_text for c in chunks])
    client.upsert(COLLECTION, wait=True, points=[
        # Qdrant wants an integer or a UUID; this one is the same on every run.
        models.PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{c.source}#{c.heading}")),
                           vector=v, payload=asdict(c))
        for c, v in zip(chunks, vectors)])
    return len(chunks)
