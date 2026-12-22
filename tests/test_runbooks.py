"""Runbook search: chunking, the index, the tool, and (if installed) the real embedding model."""

from __future__ import annotations

import pytest

from fakes import WordCountEmbedder

from netops.rag import retrieve
from netops.rag.cli import main as runbooks_cli
from netops.rag.ingest import RUNBOOK_DIR, chunk_markdown, load_chunks
from netops.rag.retrieve import RunbookIndex, build_local_index
from netops.sim.faults import FAULT_TYPES
from netops.tools import runbooks
from netops.tools.runbooks import search_runbooks
from netops.tools.schemas import SearchRunbooksInput

DOC = """# Broken widget

> Synthetic runbook.

Intro text.

## Symptoms

It squeaks.

## Act

1. Oil it.
2. Turn it.
"""


# --- Chunking ----------------------------------------------------------------------------


def test_one_chunk_per_heading_with_its_title():
    chunks = chunk_markdown("widget.md", DOC)
    assert [(c.source, c.title, c.heading) for c in chunks] == [
        ("widget.md", "Broken widget", "Symptoms"), ("widget.md", "Broken widget", "Act")]
    assert chunks[1].text == "1. Oil it.\n2. Turn it."


def test_the_embedded_text_says_which_runbook_it_is_from():
    """'It squeaks' alone could be about anything; the title is what makes it findable."""
    assert chunk_markdown("widget.md", DOC)[0].embedding_text == "Broken widget. Symptoms\nIt squeaks."


def test_a_section_without_text_gives_no_chunk():
    assert chunk_markdown("x.md", "# T\n\n## Empty\n\n## Full\n\ntext\n")[0].heading == "Full"


def test_every_runbook_is_marked_synthetic_and_every_fault_has_one():
    files = sorted(RUNBOOK_DIR.glob("*.md"))
    assert len(files) == 15
    assert all("Synthetic runbook" in f.read_text(encoding="utf-8") for f in files)
    assert {c.source for c in load_chunks()} == {f.name for f in files}
    assert set(RUNBOOK_FOR) == set(FAULT_TYPES)


# --- Index and tool ------------------------------------------------------------------------


def test_search_returns_the_best_chunks_first():
    index = build_local_index(WordCountEmbedder(), chunk_markdown("widget.md", DOC))
    hits = index.search("how to oil it", k=2)
    assert [h.heading for h in hits] == ["Act", "Symptoms"] and hits[0].score > hits[1].score
    assert hits[0].source == "widget.md" and "Oil it" in hits[0].text


def test_tool_returns_chunks(ro):
    out = search_runbooks(ro, SearchRunbooksInput(query="fibre cut splicing crew", k=2))
    assert len(out.results) == 2 and out.results[0].source == "fibre-cut.md" and out.note is None


@pytest.mark.parametrize("problem", [ModuleNotFoundError("No module named 'sentence_transformers'"),
                                     ConnectionError("cannot reach the model or Qdrant")])
def test_tool_says_so_when_search_is_unavailable(ro, monkeypatch, problem):
    """A triage without runbooks is still useful, so this is a note, not an error."""
    def broken():
        raise problem

    monkeypatch.setattr(runbooks, "open_index", broken)
    out = search_runbooks(ro, SearchRunbooksInput(query="fibre cut"))
    assert out.results == [] and "unavailable" in out.note


def test_a_server_without_the_collection_says_how_to_fill_it():
    from qdrant_client import QdrantClient
    with pytest.raises(RuntimeError, match="netops-runbooks ingest"):
        RunbookIndex(QdrantClient(":memory:"), WordCountEmbedder()).search("x", 1)


def test_cli_search_prints_source_and_heading(monkeypatch, capsys):
    monkeypatch.setattr("netops.rag.cli.open_index", lambda: build_local_index(WordCountEmbedder()))
    assert runbooks_cli(["search", "fan tray air filter", "-k", "1"]) == 0
    assert "fan-failure.md" in capsys.readouterr().out


# --- The real model ---------------------------------------------------------------------------

# What someone would type for each fault, without using the runbook's own title.
RUNBOOK_FOR = {
    "fibre_cut": ("both ends of a link lost light at the same moment", "fibre-cut.md"),
    "node_power_failure": ("element sent a dying gasp and all its links are down", "node-power-failure.md"),
    "laser_degradation": ("transmit power on an optical port has been sliding for hours", "laser-degradation.md"),
    "fan_failure": ("temperature keeps climbing and a card has reset", "fan-failure.md"),
    "link_flapping": ("link goes down and comes back again and again", "link-flapping.md"),
    "congestion": ("utilization over 90 percent, latency and packet loss rising", "congestion.md"),
    "misconfiguration": ("one service is down but others on the same links work", "service-misconfiguration.md"),
}


@pytest.fixture(scope="module")
def real_index():
    pytest.importorskip("sentence_transformers", reason="needs the rag extra")
    try:
        embedder = retrieve.SentenceTransformerEmbedder()
    except OSError as exc:  # not downloaded yet, and no network
        pytest.skip(f"embedding model not available: {exc}")
    return build_local_index(embedder)


@pytest.mark.parametrize("fault", FAULT_TYPES)
def test_real_model_finds_the_right_runbook(real_index, fault):
    """By fault name, as the prompt tells the agent to search, it comes first.

    From a description of the symptoms it is in the top 3 (the tool's default
    k); a fibre cut and a flapping link do sound alike.
    """
    description, expected = RUNBOOK_FOR[fault]
    assert real_index.search(fault.replace("_", " "), 1)[0].source == expected
    assert expected in {h.source for h in real_index.search(description, 3)}
