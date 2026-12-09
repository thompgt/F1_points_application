"""Retrieval-augmented answers about races, built from the local datasets.

The knowledge base is one short text document per race (winner, podium, pole,
fastest lap, retirements, biggest climber, and the tyre strategy when there is
tyre data) and one per season (champion and top three). It is written from the
CSVs in data/, so every fact the LLM sees comes from the app's own data.

Retrieval is TF-IDF over character n-grams with cosine similarity (scikit-learn): local, free and fast,
with no embedding model to download. To try dense retrieval instead, swap
``Retriever`` for an embedding model; the rest stays the same.

    python -m ml.race_rag              # build the index into data/rag/
    python -m ml.race_rag "Who won Monza 2019?"
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from typing import Optional

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer

import safe_io
from config import DATA_DIR, data_path
from ml import registry

INDEX_PATH = DATA_DIR / "rag" / "index.joblib"
TOP_K = 4
MIN_SCORE = 0.05   # below this nothing retrieved is about the question

SYSTEM_PROMPT = (
    "You are a Formula 1 analyst. Answer only from the race notes provided. "
    "If the notes do not contain the answer, say so plainly instead of guessing. "
    "Keep it to a short paragraph and mention the season and race you are using."
)


def _read(name: str) -> pd.DataFrame:
    return pd.read_csv(data_path(f"{name}.csv"), na_values=["\\N"])


def _fmt_driver(row) -> str:
    return f"{row['forename']} {row['surname']}"


def race_documents(results: pd.DataFrame, races: pd.DataFrame, drivers: pd.DataFrame,
                   constructors: pd.DataFrame, strategies: Optional[dict] = None,
                   circuits: Optional[pd.DataFrame] = None) -> list[dict]:
    """One plain-text note per race."""
    where = {}
    if circuits is not None:
        # People ask about "Monza", not "the Italian Grand Prix".
        where = {int(c.circuitId): f"Circuit: {c.name}, {c.location}, {c.country}."
                 for c in circuits.itertuples()}
    df = (results.merge(drivers[["driverId", "forename", "surname"]], on="driverId")
                 .merge(constructors[["constructorId", "name"]].rename(columns={"name": "team"}), on="constructorId"))
    docs = []
    for race in races.itertuples():
        rr = df[df["raceId"] == race.raceId].sort_values("positionOrder")
        if rr.empty:
            continue
        lines = [f"{race.year} {race.name} (round {race.round}, {race.date})."]
        if int(race.circuitId) in where:
            lines.append(where[int(race.circuitId)])
        podium = rr[rr["position"].notna()].head(3)
        if len(podium):
            w = podium.iloc[0]
            lines.append(f"Winner: {_fmt_driver(w)} ({w['team']})"
                         + (f" from grid P{int(w['grid'])}." if w["grid"] > 0 else " from the pit lane."))
            lines.append("Podium: " + ", ".join(f"P{i + 1} {_fmt_driver(r)} ({r['team']})"
                                               for i, (_, r) in enumerate(podium.iterrows())) + ".")
        pole = rr[rr["grid"] == 1]
        if len(pole):
            lines.append(f"Pole position: {_fmt_driver(pole.iloc[0])}.")
        if "rank" in rr and (rr["rank"] == 1).any():
            fl = rr[rr["rank"] == 1].iloc[0]
            lines.append(f"Fastest lap: {_fmt_driver(fl)} ({fl['fastestLapTime']}).")
        dnf = rr[rr["position"].isna()]
        if len(dnf):
            lines.append(f"{len(dnf)} did not finish: " + ", ".join(dnf["surname"]) + ".")
        started = rr[(rr["grid"] > 0) & rr["position"].notna()]
        if len(started):
            gains = started["grid"] - started["position"]
            best = started.loc[gains.idxmax()]
            if gains.max() > 0:
                lines.append(f"Biggest climber: {_fmt_driver(best)}, P{int(best['grid'])} to P{int(best['position'])}.")
        strat = (strategies or {}).get(int(race.raceId))
        if strat:
            lines.append(strat)
        docs.append({"id": f"race-{race.raceId}", "raceId": int(race.raceId), "year": int(race.year),
                     "title": f"{race.year} {race.name}", "text": " ".join(lines)})
    return docs


def season_documents(standings: pd.DataFrame, races: pd.DataFrame, drivers: pd.DataFrame) -> list[dict]:
    """One note per season: the champion and the top three of the final standings."""
    st = standings.merge(races[["raceId", "year", "round"]], on="raceId")
    last = st.loc[st.groupby("year")["round"].transform("max") == st["round"]]
    last = last.merge(drivers[["driverId", "forename", "surname"]], on="driverId").sort_values(["year", "position"])
    docs = []
    for year, g in last.groupby("year"):
        top = g.head(3)
        champ = top.iloc[0]
        text = (f"{year} Formula 1 World Championship. Drivers' champion: {_fmt_driver(champ)} "
                f"with {champ['points']:g} points and {int(champ['wins'])} wins. Top three: "
                + ", ".join(f"P{int(r['position'])} {_fmt_driver(r)} ({r['points']:g} pts)" for _, r in top.iterrows())
                + ".")
        docs.append({"id": f"season-{year}", "raceId": None, "year": int(year),
                     "title": f"{year} season", "text": text})
    return docs


def strategy_notes() -> dict[int, str]:
    """A sentence on the tyre strategy for every race with tyre data and a trained model."""
    from ml import degradation, strategy, tyre_store

    if degradation.load() is None:
        return {}
    notes = {}
    for race_id in tyre_store.stored_race_ids():
        res = strategy.analyse_race(race_id)
        if not res:
            continue
        opt = res["optimal"]
        best = res["best_strategist"]
        notes[race_id] = (
            f"Tyre strategy model: optimal plan {opt['stop_count']} stop(s) at lap(s) "
            + ", ".join(map(str, opt["stops"]))
            + (f"; best strategist {best['code']}, {best['time_lost_s']:.1f}s off optimal." if best else ".")
        )
    return notes


@dataclass
class Retriever:
    vectorizer: TfidfVectorizer
    matrix: object
    docs: list[dict]

    @classmethod
    def build(cls, docs: list[dict]) -> "Retriever":
        # Character n-grams inside words: "Brazilian" still finds "Brazil",
        # and a misspelt name still lands near the right driver.
        vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True,
                              min_df=2 if len(docs) >= 20 else 1)
        return cls(vec, vec.fit_transform([d["text"] for d in docs]), docs)

    def search(self, query: str, k: int = TOP_K) -> list[tuple[float, dict]]:
        scores = (self.matrix @ self.vectorizer.transform([query]).T).toarray().ravel()
        # A year in the question is a hard constraint: "Monaco 2019" should not
        # come back as Monaco 2021 because the words match better.
        years = {int(y) for y in re.findall(r"\b(19[5-9]\d|20[0-4]\d)\b", query)}
        if years:
            scores = scores * np.array([1.0 if d["year"] in years else 0.2 for d in self.docs])
        top = np.argsort(scores)[::-1][:k]
        return [(float(scores[i]), self.docs[i]) for i in top if scores[i] >= MIN_SCORE]


def build_index(include_strategy: bool = True) -> Retriever:
    results, races, drivers, constructors = (_read(n) for n in ("results", "races", "drivers", "constructors"))
    circuits = _read("circuits") if data_path("circuits.csv").is_file() else None
    strategies = strategy_notes() if include_strategy else {}
    docs = race_documents(results, races, drivers, constructors, strategies, circuits)
    docs += season_documents(_read("driver_standings"), races, drivers)
    retriever = Retriever.build(docs)
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    safe_io.dump_joblib(retriever, INDEX_PATH)
    return retriever


# Set directly (tests) to bypass the file; otherwise the index on disk, reloaded after a rebuild.
_loaded: Optional[Retriever] = None
_index = registry.Artifact(lambda: INDEX_PATH, joblib.load)


def load() -> Optional[Retriever]:
    return _loaded if _loaded is not None else _index.get()


def build_prompt(question: str, hits: list[tuple[float, dict]]) -> str:
    notes = "\n".join(f"[{i + 1}] {d['title']}: {d['text']}" for i, (_, d) in enumerate(hits))
    return f"Race notes:\n{notes}\n\nQuestion: {question}"


def answer(question: str, llm=None, timeout: float = 8.0) -> Optional[dict]:
    """Retrieve notes for ``question`` and, if an LLM answers, a grounded reply.

    Returns None when there is no index. Without a working LLM the reply is the
    retrieved notes themselves, so the feature still works offline.
    """
    retriever = load()
    if retriever is None:
        return None
    hits = retriever.search(question)
    sources = [{"title": d["title"], "raceId": d["raceId"], "score": round(s, 3)} for s, d in hits]
    if not hits:
        return {"reply": "I couldn't find anything about that in the race notes.", "sources": [], "llm": None}

    if llm is not None:
        res = llm.generate(prompt=build_prompt(question, hits), system_instruction=SYSTEM_PROMPT, timeout=timeout)
        if res.get("success") and res.get("text"):
            return {"reply": res["text"], "sources": sources,
                    "llm": {"provider": res.get("provider"), "model": res.get("model")}}

    notes = "\n".join(f"- **{d['title']}**: {d['text']}" for _, d in hits)
    return {"reply": f"Here is what the race notes say:\n\n{notes}", "sources": sources, "llm": None}


if __name__ == "__main__":
    # Go through the imported module, not __main__, so the pickled Retriever
    # refers to ml.race_rag.Retriever and the app can load it.
    from ml import race_rag as _module

    if len(sys.argv) > 1:
        out = _module.answer(" ".join(sys.argv[1:]))
        print(out["reply"] if out else "No index: run `python -m ml.race_rag` first.")
    else:
        r = _module.build_index()
        print(f"indexed {len(r.docs)} documents into {_module.INDEX_PATH}")
