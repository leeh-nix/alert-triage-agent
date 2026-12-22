"""``netops-runbooks``: search the runbooks by hand, or load them into a Qdrant server.

    netops-runbooks search "link keeps going up and down"
    netops-runbooks ingest        # only with QDRANT_URL set

The first search downloads the embedding model (about 90 MB), so running one
before a triage also saves the agent that wait.
"""

from __future__ import annotations

import argparse
import os
import sys

from netops.rag.ingest import index_chunks, load_chunks
from netops.rag.retrieve import SentenceTransformerEmbedder, open_index


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Search or index the runbooks.")
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("search", help="print the best matching runbook sections")
    search.add_argument("query")
    search.add_argument("-k", type=int, default=3, help="how many (default: 3)")
    commands.add_parser("ingest", help="load the runbooks into the server at $QDRANT_URL")
    args = parser.parse_args(argv)

    if args.command == "search":
        for hit in open_index().search(args.query, args.k):
            print(f"\n[{hit.score:.3f}] {hit.source} > {hit.heading}\n{hit.text}")
        return 0

    url = os.environ.get("QDRANT_URL")
    if not url:
        print("QDRANT_URL is not set. Without a server there is nothing to ingest: "
              "the index is built in memory on the first search.", file=sys.stderr)
        return 2
    from qdrant_client import QdrantClient
    count = index_chunks(QdrantClient(url=url), SentenceTransformerEmbedder(), load_chunks())
    print(f"Indexed {count} runbook sections at {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
