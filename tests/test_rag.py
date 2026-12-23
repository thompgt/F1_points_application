"""RAG: hybrid race-notes retrieval and the chunked, persistent season context store."""

from types import SimpleNamespace
from unittest.mock import patch

from ml import race_rag
import season_simulator as sim


DOCS = [
    {"id": "race-1", "raceId": 1, "year": 2019, "title": "2019 Monaco Grand Prix",
     "text": "Winner: Lewis Hamilton (Mercedes). Pole position: Lewis Hamilton. Fastest lap: Pierre Gasly."},
    {"id": "race-2", "raceId": 2, "year": 2021, "title": "2021 Monaco Grand Prix",
     "text": "Winner: Max Verstappen (Red Bull). Pole position: Charles Leclerc did not start."},
    {"id": "race-3", "raceId": 3, "year": 2019, "title": "2019 Italian Grand Prix",
     "text": "Circuit: Monza. Winner: Charles Leclerc (Ferrari). Fastest lap: Lewis Hamilton."},
    {"id": "season-2019", "raceId": None, "year": 2019, "title": "2019 season",
     "text": "Drivers' champion: Lewis Hamilton with 413 points and 11 wins."},
]


def test_hybrid_search_finds_exact_words_and_respects_the_year():
    r = race_rag.Retriever.build(DOCS, data_version="v1")
    assert r.word_vectorizer is not None
    top = r.search("fastest lap Monaco 2019")[0][1]
    assert top["id"] == "race-1"
    assert r.search("Monaco 2021")[0][1]["id"] == "race-2"
    assert r.search("who won at Monza in 2019")[0][1]["id"] == "race-3"


def test_old_pickled_index_without_word_matrix_still_searches():
    new = race_rag.Retriever.build(DOCS)
    old = race_rag.Retriever(new.vectorizer, new.matrix, DOCS)   # the pre-hybrid shape
    assert old.search("Monaco 2019")[0][1]["year"] == 2019


def test_answer_cites_sources_and_flags_a_stale_index(monkeypatch):
    monkeypatch.setattr(race_rag, "_loaded", race_rag.Retriever.build(DOCS, data_version="old"))
    monkeypatch.setattr(race_rag, "_current_version", lambda: "new")
    out = race_rag.answer("Monaco 2019 pole", llm=None)
    assert out["stale"] is True and out["data_version"] == "old"
    assert out["sources"][0]["n"] == 1 and "[1]" in out["reply"]


def test_chunk_text_bounds_size_and_overlaps():
    text = "\n".join(f"Paragraph {i} " + "word " * 60 for i in range(20))
    chunks = sim.chunk_text(text, size=400, overlap=80)
    assert len(chunks) > 3 and all(len(c) <= 400 + 80 + 5 for c in chunks)
    assert chunks[0][-40:] in chunks[1]   # overlap carries context across the boundary


def _section(title, text, children=()):
    return SimpleNamespace(title=title, text=text, sections=list(children))


def test_page_chunks_cover_sections_and_skip_references():
    page = SimpleNamespace(summary="The 2021 season was close.", sections=[
        _section("Season report", "Verstappen and Hamilton fought all year.",
                 [_section("Abu Dhabi", "A final-lap pass decided it.")]),
        _section("References", "cite cite cite"),
    ])
    chunks = sim.page_chunks(page)
    assert [c["section"] for c in chunks] == ["Summary", "Season report", "Season report > Abu Dhabi"]


class _FakeCollection:
    def __init__(self):
        self.rows = {}

    def upsert(self, documents, metadatas, ids):
        self.rows.update({i: (d, m) for i, d, m in zip(ids, documents, metadatas)})

    def get(self, where=None, limit=None):
        ids = [i for i, (_, m) in self.rows.items() if m["year"] == where["year"]]
        return {"ids": ids[:limit]}

    def query(self, query_texts, n_results, where):
        hits = [(d, m) for d, m in self.rows.values() if m["year"] == where["year"]][:n_results]
        return {"documents": [[d for d, _ in hits]], "metadatas": [[m for _, m in hits]]}


def test_season_context_ingests_once_and_returns_numbered_chunks():
    page = SimpleNamespace(summary="Summary text.", text="full", fullurl="u", exists=lambda: True,
                           sections=[_section("Report", "Report text.")])
    simulator = sim.SeasonSimulator.__new__(sim.SeasonSimulator)
    simulator.collection = _FakeCollection()
    simulator.wiki = SimpleNamespace(page=lambda title: page)
    with patch.object(simulator, "fetch_wikipedia_season_data", wraps=simulator.fetch_wikipedia_season_data) as fetch:
        first = simulator.query_season_context(2021)
        simulator.query_season_context(2021)
    assert fetch.call_count == 1                       # persisted: second call does not refetch
    assert first.startswith("[1] (Summary) Summary text.") and "[2] (Report) Report text." in first
