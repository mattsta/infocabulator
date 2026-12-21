"""Topic runs (M7.8): clusters found by meaning, persisted so pages load instantly."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from .database import Database, dt_from_db, dt_to_db

NO_TOPIC = -1


@dataclass(frozen=True, slots=True)
class Topic:
    cluster: int
    name: str  # c-TF-IDF terms
    label: str  # optional LLM label
    cohesion: float
    stability: float | None
    members: tuple[tuple[str, float], ...]  # core: (item key, typicality), most typical first
    also: tuple[tuple[str, float, str], ...] = ()  # also fits: (key, similarity, section)
    stable_id: int | None = None  # the same topic across runs (matched by shared pages)

    @property
    def title(self) -> str:
        return self.label or self.name


@dataclass(frozen=True, slots=True)
class TopicRun:
    id: int
    created_at: datetime
    profile: str
    params: dict
    items: int
    noise: int
    topics: tuple[Topic, ...]


class TopicRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def save(
        self,
        now: datetime,
        profile: str,
        params: dict,
        topics: list[Topic],
        noise_keys: list[str],
    ) -> int:
        with self._db.transaction():
            run_id = self._db.execute(
                "INSERT INTO topic_runs (created_at, profile, params, items, noise) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    dt_to_db(now),
                    profile,
                    json.dumps(params),
                    sum(len(t.members) for t in topics) + len(noise_keys),
                    len(noise_keys),
                ),
            ).lastrowid
            for t in topics:
                self._db.execute(
                    "INSERT INTO topics (run_id, cluster, name, label, cohesion, stability, "
                    "stable_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (run_id, t.cluster, t.name, t.label, t.cohesion, t.stability, t.stable_id),
                )
                self._db.executemany(
                    "INSERT INTO topic_members (run_id, cluster, item_key, typicality) "
                    "VALUES (?, ?, ?, ?)",
                    [(run_id, t.cluster, key, typ) for key, typ in t.members],
                )
                self._db.executemany(
                    "INSERT INTO topic_members (run_id, cluster, item_key, typicality, via, "
                    "section) VALUES (?, ?, ?, ?, 'also', ?)",
                    [(run_id, t.cluster, key, sim, section) for key, sim, section in t.also],
                )
            self._db.executemany(
                "INSERT INTO topic_members (run_id, cluster, item_key, typicality) "
                "VALUES (?, -1, ?, 0)",
                [(run_id, key) for key in noise_keys],
            )
            # keep the last few runs only
            self._db.execute(
                "DELETE FROM topic_runs WHERE id NOT IN "
                "(SELECT id FROM topic_runs ORDER BY id DESC LIMIT 5)"
            )
        return run_id

    def latest(self) -> TopicRun | None:
        row = self._db.query_one("SELECT * FROM topic_runs ORDER BY id DESC LIMIT 1")
        if row is None:
            return None
        members: dict[int, list[tuple[str, float]]] = {}
        also: dict[int, list[tuple[str, float, str]]] = {}
        for r in self._db.query(
            "SELECT cluster, item_key, typicality, via, section FROM topic_members "
            "WHERE run_id = ? ORDER BY typicality DESC",
            (row["id"],),
        ):
            if r["via"] == "also":
                also.setdefault(r["cluster"], []).append(
                    (r["item_key"], r["typicality"], r["section"])
                )
            else:
                members.setdefault(r["cluster"], []).append((r["item_key"], r["typicality"]))
        topics = tuple(
            Topic(
                cluster=t["cluster"],
                name=t["name"],
                label=t["label"],
                cohesion=t["cohesion"],
                stability=t["stability"],
                members=tuple(members.get(t["cluster"], ())),
                also=tuple(also.get(t["cluster"], ())),
                stable_id=t["stable_id"],
            )
            for t in self._db.query(
                "SELECT * FROM topics WHERE run_id = ? ORDER BY cluster", (row["id"],)
            )
        )
        return TopicRun(
            id=row["id"],
            created_at=dt_from_db(row["created_at"]),
            profile=row["profile"],
            params=json.loads(row["params"]),
            items=row["items"],
            noise=row["noise"],
            topics=topics,
        )

    def run_keys(self, run_id: int) -> set[str]:
        """Every page a run looked at (members and "no clear topic")."""
        rows = self._db.query(
            "SELECT DISTINCT item_key FROM topic_members WHERE run_id = ?", (run_id,)
        )
        return {r[0] for r in rows}

    def topics_of(self, run_id: int) -> dict[str, list[int]]:
        """Item → every topic it belongs to (core first, then "also fits"); [-1] = none."""
        rows = self._db.query(
            "SELECT item_key, cluster FROM topic_members WHERE run_id = ? "
            "ORDER BY via = 'also', typicality DESC",
            (run_id,),
        )
        out: dict[str, list[int]] = {}
        for r in rows:
            out.setdefault(r["item_key"], []).append(r["cluster"])
        return {k: ([c for c in cs if c != -1] or [-1]) for k, cs in out.items()}

    def set_label(self, run_id: int, cluster: int, label: str) -> None:
        self._db.execute(
            "UPDATE topics SET label = ? WHERE run_id = ? AND cluster = ?",
            (label, run_id, cluster),
        )
