# LCE Contributor & Agent Instructions

Authority order: current source code -> executable tests & `pyproject.toml` -> [ARCHITECTURE.md](ARCHITECTURE.md) & `docs/architecture/` -> historical notes.

## Canonical SSOT & Architectural Invariants

- **Raw evidence is sole authority**: `src/lce/reference_memory/` (`RawEvidence`, `SemanticBlock`, `ProjectionSubstrate`) is the only factual authority. Derived Lines, Surfaces, Worktrees, and Baselines are rebuildable and must never feed back as evidence; accepted Baseline revisions are immutable.
- **Zero runtime dependencies**: `lce-core` has zero runtime dependencies (`pyproject.toml`) and never depends on `mind_runtime`. Preserve all cross-repo public symbols listed in [ARCHITECTURE.md](ARCHITECTURE.md).
- **No `docs/superpowers/` residue**: Do not add transient agent plans or scratch documents under `docs/superpowers/`, and never treat `docs/superpowers/` as architecture authority.

## Information Density & Anti-Entropy Ratchets

- **Untrusted boundaries**: SQLite persistence (`src/lce/store/sqlite_store.py`), external/MR-Mem port adapters (`src/lce/integrations/`, `src/lce/contracts/external_memory.py`), semantic providers (`src/lce/semantic/`), and verification/replay CLIs (`scripts/`). Parse once at the boundary; keep core domain free of blind `except Exception` swallows and defensive `getattr` armor.
- **Verification & static ratchets**: `python scripts/verify.py` enforces `pytest`, strict `mypy src/lce`, strict `ruff check src tests` (`E4, E9, F, I, BLE001, S110` at 0), and monotonic `scripts/check_ruff_baseline.py` (`E, F, I, UP, B, BLE001, C901, S110`, `max-complexity = 15`). Existing debt may only shrink; `F821`, `BLE001`, `S110`, and `I001` are forbidden.
- **No internal private mocks**: Prefer real SQLite stores and boundary fakes; keep temporal-cutoff, replay-recovery, and fault-matrix oracles strict.
- **Net-LOC discipline**: Bugfixes and refactors must review `Net LOC` (prefer shrinking or neutral diff); new features must minimize abstraction layers and keep core domain zero-swallow.
