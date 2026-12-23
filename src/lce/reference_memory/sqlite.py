"""SQLite Reference Memory implementation with canonical/derived separation."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from lce.reference_memory.contracts import (
    AuditEvent,
    CompilerCheckpoint,
    RawEvidence,
    SemanticBlock,
    VectorProjection,
)
from lce.reference_memory.projection_state import SqliteProjectionStateStore

_RAW_EVIDENCE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS raw_evidence (
    evidence_id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    known_at TEXT,
    ordering_key TEXT NOT NULL,
    provenance_json TEXT NOT NULL,
    state TEXT NOT NULL,
    superseded_by TEXT,
    created_at TEXT NOT NULL,
    CHECK (state IN ('VALID', 'INVALID', 'SUPERSEDED'))
);
CREATE TABLE IF NOT EXISTS raw_evidence_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    evidence_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    reason TEXT,
    occurred_at TEXT NOT NULL,
    FOREIGN KEY (evidence_id) REFERENCES raw_evidence(evidence_id)
);
"""

_RAW_EVIDENCE_FK = ",\n    FOREIGN KEY (evidence_id) REFERENCES raw_evidence(evidence_id)"


class ReferenceMemoryStore:
    """Restart-safe local Memory substrate for standalone LCE."""

    DB_FILENAME = "reference_memory.sqlite"

    def __init__(self, storage_root: Path | str) -> None:
        self._root = Path(storage_root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._db_path = self._root / self.DB_FILENAME
        self._conn: sqlite3.Connection | None = sqlite3.connect(
            str(self._db_path), timeout=30.0
        )
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(_RAW_EVIDENCE_SCHEMA_SQL)
        columns = {
            str(row[1])
            for row in self._conn.execute("PRAGMA table_info(raw_evidence)")
        }
        if "known_at" not in columns:
            self._conn.execute(
                "ALTER TABLE raw_evidence ADD COLUMN known_at TEXT"
            )
        self._conn.execute(
            "UPDATE raw_evidence SET known_at = occurred_at WHERE known_at IS NULL"
        )
        self._projection = SqliteProjectionStateStore._attach(
            self._conn,
            self._db_path,
            raw_evidence_fk=_RAW_EVIDENCE_FK,
            owner_name="ReferenceMemoryStore",
        )
        self._backfill_legacy_derived_known_at()
        self._conn.commit()
        self._backfill_block_states()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def reset_derived_projection(self) -> None:
        """Delete rebuildable cognition state while retaining Raw Evidence."""
        self._projection.reset_derived_projection()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
            self._projection._conn = None

    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("ReferenceMemoryStore is closed")
        return self._conn

    @staticmethod
    def _parse_datetime(value: str) -> datetime:
        return SqliteProjectionStateStore._parse_datetime(value)

    def _resolve_legacy_raw_known_at(
        self, raw_evidence_ids: tuple[str, ...]
    ) -> datetime:
        db = self._db()
        known_times: list[datetime] = []
        for evidence_id in raw_evidence_ids:
            row = db.execute(
                "SELECT known_at, occurred_at FROM raw_evidence WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError(
                    "cannot migrate derived_known_at: missing Raw Evidence "
                    f"{evidence_id!r}"
                )
            known_times.append(self._parse_datetime(str(row[0] or row[1])))
        return max(known_times)

    def _backfill_legacy_derived_known_at(self) -> None:
        """Derive legacy state knowledge time from authoritative Raw inputs."""
        self._projection.backfill_legacy_derived_known_at(
            self._resolve_legacy_raw_known_at
        )

    @staticmethod
    def _canonical_provenance(provenance: Mapping[str, object]) -> str:
        if not provenance.get("source") or provenance.get("canonical") is not True:
            raise ValueError("canonical source provenance is required")
        if provenance.get("derived") is True:
            raise ValueError("derived cognition cannot be written as evidence")
        return json.dumps(dict(provenance), ensure_ascii=False, sort_keys=True)

    def add_evidence(self, item: RawEvidence) -> RawEvidence:
        provenance_json = self._canonical_provenance(item.provenance)
        db = self._db()
        existing = db.execute(
            "SELECT content, occurred_at, known_at, ordering_key, "
            "provenance_json, state, superseded_by "
            "FROM raw_evidence WHERE evidence_id = ?",
            (item.evidence_id,),
        ).fetchone()
        if existing is not None:
            expected = (
                item.content,
                item.occurred_at.isoformat(),
                item.effective_known_at.isoformat(),
                item.effective_ordering_key,
                provenance_json,
            )
            if tuple(existing[:5]) != expected:
                raise ValueError(
                    f"evidence_id '{item.evidence_id}' already has different immutable content"
                )
            return RawEvidence(
                evidence_id=item.evidence_id,
                content=existing[0],
                occurred_at=self._parse_datetime(existing[1]),
                known_at=self._parse_datetime(existing[2]),
                ordering_key=existing[3],
                provenance=json.loads(existing[4]),
                state=existing[5],
                superseded_by=existing[6],
            )
        now = datetime.now(UTC).isoformat()
        db.execute(
            """
            INSERT INTO raw_evidence (
                evidence_id, content, occurred_at, known_at, ordering_key,
                provenance_json, state, superseded_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.evidence_id,
                item.content,
                item.occurred_at.isoformat(),
                item.effective_known_at.isoformat(),
                item.effective_ordering_key,
                provenance_json,
                item.state,
                item.superseded_by,
                now,
            ),
        )
        db.execute(
            "INSERT INTO raw_evidence_events(evidence_id, event_type, reason, occurred_at) "
            "VALUES (?, 'ADMITTED', NULL, ?)",
            (item.evidence_id, now),
        )
        db.commit()
        return item

    def get_evidence(self, evidence_id: str) -> RawEvidence:
        row = self._db().execute(
            "SELECT evidence_id, content, occurred_at, known_at, ordering_key, "
            "provenance_json, state, superseded_by "
            "FROM raw_evidence WHERE evidence_id = ?",
            (evidence_id,),
        ).fetchone()
        if row is None:
            raise KeyError(evidence_id)
        return RawEvidence(
            evidence_id=row[0],
            content=row[1],
            occurred_at=self._parse_datetime(row[2]),
            known_at=self._parse_datetime(row[3]),
            ordering_key=row[4],
            provenance=json.loads(row[5]),
            state=row[6],
            superseded_by=row[7],
        )

    def list_current_valid_evidence(self) -> tuple[RawEvidence, ...]:
        rows = self._db().execute(
            "SELECT evidence_id FROM raw_evidence "
            "WHERE state = 'VALID' AND superseded_by IS NULL "
            "ORDER BY ordering_key, evidence_id"
        ).fetchall()
        return tuple(self.get_evidence(row[0]) for row in rows)

    def evidence_valid_at(
        self,
        evidence_id: str,
        cutoff: datetime,
    ) -> bool:
        if cutoff.tzinfo != UTC:
            raise ValueError("cutoff must be UTC")
        item = self.get_evidence(evidence_id)
        if item.effective_known_at > cutoff:
            return False
        lifecycle = self._db().execute(
            """
            SELECT event_type, occurred_at
            FROM raw_evidence_events
            WHERE evidence_id = ?
              AND event_type IN ('INVALIDATED', 'SUPERSEDED')
            ORDER BY event_id
            """,
            (evidence_id,),
        ).fetchall()
        if lifecycle:
            return not any(
                self._parse_datetime(str(row[1])) <= cutoff
                for row in lifecycle
            )
        return item.current_valid

    def invalidate(self, evidence_id: str, *, reason: str) -> None:
        item = self.get_evidence(evidence_id)
        db = self._db()
        if item.state == "INVALID":
            return
        db.execute(
            "UPDATE raw_evidence SET state = 'INVALID', superseded_by = NULL "
            "WHERE evidence_id = ?",
            (evidence_id,),
        )
        db.execute(
            "INSERT INTO raw_evidence_events(evidence_id, event_type, reason, occurred_at) "
            "VALUES (?, 'INVALIDATED', ?, ?)",
            (evidence_id, reason, datetime.now(UTC).isoformat()),
        )
        db.commit()

    def supersede(self, evidence_id: str, replacement_evidence_id: str) -> None:
        self.get_evidence(evidence_id)
        replacement = self.get_evidence(replacement_evidence_id)
        if not replacement.current_valid:
            raise ValueError("replacement evidence must be current-valid")
        db = self._db()
        db.execute(
            "UPDATE raw_evidence SET state = 'SUPERSEDED', superseded_by = ? "
            "WHERE evidence_id = ?",
            (replacement_evidence_id, evidence_id),
        )
        db.execute(
            "INSERT INTO raw_evidence_events(evidence_id, event_type, reason, occurred_at) "
            "VALUES (?, 'SUPERSEDED', ?, ?)",
            (evidence_id, replacement_evidence_id, datetime.now(UTC).isoformat()),
        )
        db.commit()

    def audit_events(self, evidence_id: str) -> tuple[AuditEvent, ...]:
        rows = self._db().execute(
            "SELECT evidence_id, event_type, reason, occurred_at FROM raw_evidence_events "
            "WHERE evidence_id = ? ORDER BY event_id",
            (evidence_id,),
        ).fetchall()
        return tuple(
            AuditEvent(row[0], row[1], row[2], self._parse_datetime(row[3]))
            for row in rows
        )

    @staticmethod
    def _with_derived_known_at(block: SemanticBlock) -> SemanticBlock:
        return SqliteProjectionStateStore._with_derived_known_at(block)

    def _block_is_current_valid(self, block: SemanticBlock) -> bool:
        return all(
            self.get_evidence(evidence_id).current_valid
            for evidence_id in block.raw_evidence_ids
        )

    def put_semantic_block(self, block: SemanticBlock) -> SemanticBlock:
        self._db()
        for evidence_id in block.raw_evidence_ids:
            self.get_evidence(evidence_id)
        block = self._with_derived_known_at(block)
        return self._projection._put_semantic_block(block, self._write_current_state)

    def extend_semantic_block(
        self,
        block_id: str,
        *,
        content: str | None,
        evidence_id: str,
        occurred_at: datetime,
        derived_known_at: datetime,
    ) -> SemanticBlock:
        """Extend an open semantic stream while retaining its stable block ID."""
        current = self.get_semantic_block(block_id)
        self.get_evidence(evidence_id)
        updated = self._projection._build_extended_block(
            current,
            content=content,
            evidence_id=evidence_id,
            occurred_at=occurred_at,
            derived_known_at=derived_known_at,
        )
        with self._db():
            return self._write_current_state(self._db(), updated)

    @staticmethod
    def _state_id(block: SemanticBlock) -> str:
        return SqliteProjectionStateStore._state_id(block)

    def _write_current_state(
        self, db: sqlite3.Connection, block: SemanticBlock
    ) -> SemanticBlock:
        return self._projection._write_current_state(db, block)

    def commit_compilation(
        self,
        *,
        evidence_id: str,
        lineage_id: str,
        block_states: tuple[SemanticBlock, ...],
        block_ids: tuple[str, ...],
        decision: Mapping[str, object],
        checkpoint: CompilerCheckpoint,
    ) -> None:
        """Atomically persist one compiler unit, marker, and checkpoint."""
        db = self._db()
        with db:
            for block in block_states:
                self._write_current_state(db, block)
            self._projection._record_compiled_evidence_db(
                db, evidence_id, lineage_id, block_ids, decision
            )
            self._save_checkpoint(db, checkpoint)
            self._projection._mark_pipeline_stage_db(db, evidence_id, "compiled", None)

    def _backfill_block_states(self) -> None:
        db = self._db()
        rows = db.execute(
            "SELECT block_id, content, occurred_start, occurred_end, "
            "compiler_version, lineage_id, metadata_json FROM semantic_blocks"
        ).fetchall()
        with db:
            for row in rows:
                exists = db.execute(
                    "SELECT 1 FROM semantic_block_states WHERE block_id = ? LIMIT 1",
                    (row[0],),
                ).fetchone()
                if exists is not None:
                    continue
                evidence_ids = tuple(
                    item[0]
                    for item in db.execute(
                        "SELECT evidence_id FROM semantic_block_evidence "
                        "WHERE block_id = ? ORDER BY rowid",
                        (row[0],),
                    ).fetchall()
                )
                legacy_known_at = max(
                    self.get_evidence(evidence_id).effective_known_at
                    for evidence_id in evidence_ids
                )
                block = SemanticBlock(
                    block_id=row[0],
                    content=row[1],
                    raw_evidence_ids=evidence_ids,
                    occurred_start=self._parse_datetime(row[2]),
                    occurred_end=self._parse_datetime(row[3]),
                    compiler_version=row[4],
                    lineage_id=row[5],
                    metadata=json.loads(row[6]),
                    derived_known_at=legacy_known_at,
                )
                self._write_current_state(db, block)

    def get_semantic_block(self, block_id: str) -> SemanticBlock:
        return self._projection.get_semantic_block(block_id)

    def get_semantic_block_state(self, state_id: str) -> SemanticBlock:
        return self._projection.get_semantic_block_state(state_id)

    def list_semantic_blocks(
        self, *, current_valid_only: bool = True
    ) -> tuple[SemanticBlock, ...]:
        blocks = self._projection.list_semantic_blocks()
        if not current_valid_only:
            return blocks
        return tuple(block for block in blocks if self._block_is_current_valid(block))

    def list_semantic_block_states(
        self, *, current_valid_only: bool = True
    ) -> tuple[SemanticBlock, ...]:
        states = self._projection.list_semantic_block_states()
        if not current_valid_only:
            return states
        return tuple(state for state in states if self._block_is_current_valid(state))

    def list_semantic_blocks_at_cutoff(
        self, cutoff: datetime, *, current_valid_only: bool = True
    ) -> tuple[SemanticBlock, ...]:
        return self._projection._latest_states_at_cutoff(
            self.list_semantic_block_states(current_valid_only=current_valid_only),
            cutoff,
        )

    def list_semantic_blocks_at_knowledge_cutoff(
        self, cutoff: datetime, *, current_valid_only: bool = True
    ) -> tuple[SemanticBlock, ...]:
        """Return the latest block states whose source evidence was known by cutoff.

        Logical placement remains on SemanticBlock.occurred_*; this method only
        controls epistemic visibility. A late-known historical state can
        therefore enter the current reconstruction without leaking into an
        earlier knowledge cutoff.
        """
        if cutoff.tzinfo != UTC:
            raise ValueError("cutoff must be UTC")
        latest: dict[str, SemanticBlock] = {}
        for state in self.list_semantic_block_states(current_valid_only=False):
            try:
                visible = all(
                    (
                        self.evidence_valid_at(evidence_id, cutoff)
                        if current_valid_only
                        else self.get_evidence(evidence_id).effective_known_at <= cutoff
                    )
                    for evidence_id in state.raw_evidence_ids
                )
            except KeyError:
                visible = False
            if (
                not visible
                or state.derived_known_at is None
                or state.derived_known_at > cutoff
            ):
                continue
            prior = latest.get(state.block_id)
            if prior is None or state.state_version > prior.state_version:
                latest[state.block_id] = state
        return tuple(
            sorted(
                latest.values(),
                key=lambda block: (block.occurred_start, block.block_id),
            )
        )

    def delete_vector_index(self) -> None:
        self._projection.delete_vector_index()

    def rebuild_vector_index(
        self,
        embedder: Callable[[SemanticBlock], tuple[float, ...]],
        *,
        index_version: str,
    ) -> None:
        self._projection._replace_vector_index(
            self._projection.list_semantic_block_states(),
            embedder,
            index_version=index_version,
            include_current=self._block_is_current_valid,
        )

    def vector_projection_ids(self) -> tuple[str, ...]:
        return self._projection.vector_projection_ids()

    def get_vector(
        self, block_id: str, *, state_id: str | None = None
    ) -> VectorProjection:
        return self._projection.get_vector(block_id, state_id=state_id)

    def save_checkpoint(self, checkpoint: CompilerCheckpoint) -> None:
        with self._db():
            self._save_checkpoint(self._db(), checkpoint)

    @staticmethod
    def _save_checkpoint(
        db: sqlite3.Connection, checkpoint: CompilerCheckpoint
    ) -> None:
        SqliteProjectionStateStore._save_checkpoint(db, checkpoint)

    def get_checkpoint(self, lineage_id: str) -> CompilerCheckpoint | None:
        return self._projection.get_checkpoint(lineage_id)

    def record_compiled_evidence(
        self,
        evidence_id: str,
        lineage_id: str,
        block_ids: tuple[str, ...],
        decision: Mapping[str, object],
    ) -> None:
        with self._db():
            self._projection._record_compiled_evidence_db(
                self._db(), evidence_id, lineage_id, block_ids, decision
            )

    def mark_pending_failure(
        self, lineage_id: str, *, evidence_id: str, ordering_key: str
    ) -> None:
        self.save_checkpoint(
            self._projection._pending_failure_checkpoint(
                lineage_id, evidence_id=evidence_id, ordering_key=ordering_key
            )
        )

    def get_pipeline_stage(self, evidence_id: str) -> str | None:
        return self._projection.get_pipeline_stage(evidence_id)

    def get_pipeline_progress(
        self, evidence_id: str
    ) -> tuple[str, str | None] | None:
        return self._projection.get_pipeline_progress(evidence_id)

    def mark_pipeline_stage(
        self, evidence_id: str, stage: str, *, fingerprint: str | None = None
    ) -> None:
        self._projection.mark_pipeline_stage(
            evidence_id, stage, fingerprint=fingerprint
        )

    def compiled_block_ids(self, evidence_id: str) -> tuple[str, ...] | None:
        return self._projection.compiled_block_ids(evidence_id)
