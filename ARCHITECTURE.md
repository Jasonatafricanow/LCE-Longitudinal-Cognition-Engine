# LCE architecture (one-page map)

A short map for someone about to change or reproduce the code: how the `lce` packages depend on each
other, the names other repositories import, and the mistakes already made once. Detailed boundaries are
in [docs/architecture/LCE_V1_BOUNDARIES.md](docs/architecture/LCE_V1_BOUNDARIES.md) and
[docs/architecture/CORE_RUNTIME_BOUNDARY.md](docs/architecture/CORE_RUNTIME_BOUNDARY.md); negative results
are in [docs/research/FINDINGS.md](docs/research/FINDINGS.md).

**Role.** LCE is a standalone research and reproduction library: the self-contained implementation of
the rule that derived structure must never become new evidence. It is not a runtime dependency of Mind
Runtime's production path, which goes through MR-Mem
([Mind-Runtime ADR-0036](https://github.com/Jasonatafricanow/Mind-Runtime/blob/main/docs/adr/0036-memory-authority-consolidates-on-mr-mem.md)).
Active memory work continues in [MR-Mem](https://github.com/Jasonatafricanow/MR-Mem).

Checked against `master` on 2026-12-05.

## 1. Core module dependencies

One package, `lce` (distribution `lce-core`), no runtime dependencies ([`pyproject.toml`](pyproject.toml)).

```mermaid
flowchart TB
  RM["reference_memory/<br/>Raw Evidence, SemanticBlock,<br/>validity, projection state"]
  SEM["semantic/<br/>block compiler + providers"] --> RM
  ST["store/<br/>SQLite Baseline store"] --> RM
  CT["contracts/<br/>Baseline, consolidation,<br/>external memory"] --> RM
  ST --> CT
  STR["structure/<br/>trajectory, frontier, surface"] --> ST & RM
  COG["cognition/<br/>worktree, promotion, line graph,<br/>convergence, inspiration, rejection"] --> ST & CT & RM
  STR <--> COG
  CORE["core/<br/>LceCore, LceProjectionCore"] --> COG & STR & SEM & ST
  RA["read_api.py<br/>AcceptedUnderstandingReadAPI"] --> COG & ST
  INT["integrations/<br/>MR-Mem adapters"] --> CORE
```

| Package | Owns |
|---|---|
| [`reference_memory/`](src/lce/reference_memory) | The only factual authority: `RawEvidence`, `SemanticBlock`, bitemporal visibility, `ProjectionSubstrate` |
| [`semantic/`](src/lce/semantic) | Semantic block compilation; `SemanticDecisionProvider` is the model seam |
| [`structure/`](src/lce/structure) | Path B: overlapping trajectories, frontier discovery, cross-Line Surfaces |
| [`cognition/`](src/lce/cognition) | Draft worktree, promotion to accepted Baselines, Line graph, convergence, rejection ledger, Inspiration Material |
| [`store/`](src/lce/store) | `SqliteBaselineStore` (accepted, immutable revisions) |
| [`core/`](src/lce/core) | `LceCore` and `LceProjectionCore`: the entry points that wire the above |
| [`read_api.py`](src/lce/read_api.py) | Read-only access to accepted understanding |

`core` ↔ `cognition` and `structure` ↔ `cognition` import each other; there is no strict layer order
between them.

## 2. Interface contracts

What MR-Mem and Mind-Runtime import today (checked by grepping both repositories). Changing these names
or their meaning breaks them:

| Name | Used by |
|---|---|
| `lce.store.sqlite_store.SqliteBaselineStore` | MR-Mem (`integrations/lce_path_a.py`), Mind-Runtime (`integrations/lce*.py`) |
| `lce.contracts.external_memory.MemoryItemView` | both |
| `lce.cognition.external.PrecomputedDraftInput`, `PrecomputedDraftIntake` | both (MR-Mem Path A handoff, Mind-Runtime Thread compilation) |
| `lce.cognition.worktree.DraftRevisionStore` | MR-Mem |
| `lce.cognition.worktree.CognitionWorktreeStore` | Mind-Runtime |
| `lce.core.engine.LceCore`, `lce.core.projection.LceProjectionCore` | Mind-Runtime |
| `lce.read_api.AcceptedUnderstandingReadAPI` | Mind-Runtime |
| `lce.reference_memory.contracts.RawEvidence`, `SemanticBlock`; `lce.reference_memory.composite.ProjectionSubstrate` | Mind-Runtime |

Pins: MR-Mem's `[lce]` extra pins commit `5228475`; Mind-Runtime CI pins `f6a4bc8`. Rules that hold
across every entry point: derived Lines, Surfaces, Worktrees and Baselines are rebuildable and never fed
back as evidence; accepted Baseline revisions are immutable; reads go through the read API only.

## 3. Pitfalls already hit

| What went wrong | Fix | Guard now |
|---|---|---|
| An interrupted `replay_projection_from_sources` left half-reset derived state that still served reads. | [#59](https://github.com/Jasonatafricanow/LCE-Longitudinal-Cognition-Engine/pull/59): `replay_in_progress` marker; reads raise `StaleLineGraphError` until replay finishes. | 6 kill-point tests |
| After a hard kill, some entry points bypassed Line recovery; derived "known at" time was guessed from wall clock or row creation time. | [#40](https://github.com/Jasonatafricanow/LCE-Longitudinal-Cognition-Engine/pull/40), [#41](https://github.com/Jasonatafricanow/LCE-Longitudinal-Cognition-Engine/pull/41): one recovery funnel; `derived_known_at` is producer-owned. | Recovery fault matrices |
| A support-only Baseline revision made support identity order-sensitive, so the same support in another order looked like a change. | [#43](https://github.com/Jasonatafricanow/LCE-Longitudinal-Cognition-Engine/pull/43) | Permutation regression tests |
| Same meaning with changed support was suppressed as "no change"; CJK text missed lexical read recall. | [#42](https://github.com/Jasonatafricanow/LCE-Longitudinal-Cognition-Engine/pull/42): `SUPPORT_UPDATE` revision; NFKC/casefold + CJK bigrams. | Read/provenance tests |
| A rejected Baseline stayed an accepted premise in the reasoning frontier. | [#44](https://github.com/Jasonatafricanow/LCE-Longitudinal-Cognition-Engine/pull/44), [#45](https://github.com/Jasonatafricanow/LCE-Longitudinal-Cognition-Engine/pull/45): exact rejected closures are left out until new evidence or an explicit reopen. | Frontier regression tests |
| Research method: raw-text similarity, fixed time buckets, model-judged trends and exclusive clustering each failed in turn. | Kept as negative results in the [README](README.md#why-the-pipeline-changed) and [FINDINGS.md](docs/research/FINDINGS.md). | Temporal cutoffs, replay and negative controls |

## 4. Rules a change must keep

- Raw Evidence is the only authority; nothing derived becomes evidence because it was saved or reused.
- No later evidence may shape an earlier claim (temporal cutoffs in every experiment).
- A green test is not a result: keep the oracle strict (recovery matrices, invalidation tests).
- Verification gate: `python scripts/verify.py` (pytest, strict mypy over `src/lce`, Ruff).
