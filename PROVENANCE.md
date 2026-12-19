# Provenance

**Aedelgard Core** is produced and copyrighted by **Millenion AB** (Sweden) and released under the [MIT License](LICENSE).

## How this repository is published

`avasol/aedelgard-core` is a clean-root public export of Millenion AB's private development trunk (`aedelgard-body`, 1,800+ commits). We publish a squashed export rather than the raw trunk history for one reason: early trunk commits contained local machine paths, private operational notes, and release-signing choreography that do not belong in a public repository.

- **Initial public export tag:** `v1.28.153-mind` (source trunk commit `7c778c7`, exported `2026-11-29`).
- **Exporter:** [`scripts/export_public.py`](scripts/export_public.py) — deterministic `git archive` export with `export-ignore` rules and a pre-export hygiene scan.

## How this codebase is built

Aedelgard is built using Aedelgard itself ("dogfooding"):

- **Architecture, security boundaries, specifications, acceptance tests, and release gates** are directed and owned by Millenion AB's engineering team and its primary Aedelgard mind.
- **Implementation commits** are routinely delegated to sandboxed **Worker Drones** (see [`docs/TERMINOLOGY.md`](docs/TERMINOLOGY.md)) that edit throwaway copies against protected acceptance tests, after which every diff is reviewed and verified on a clean checkout before merging.

## Reading the codebase

- **Why code comments cite `SPEC_*.md` files that are not in this repo:** Internal working specs, operational ledgers, and release-signing runbooks are excluded from the public export via `.gitattributes`. The authoritative public contracts live in `tests/`, [`docs/TERMINOLOGY.md`](docs/TERMINOLOGY.md), [`docs/THREE_BODIES.md`](docs/THREE_BODIES.md), [`docs/VERSIONS.md`](docs/VERSIONS.md), and the separately published [Aedelgard Mind Format](https://github.com/avasol/aedelgard-mind-format) (CC BY 4.0).
- **Why `galadriel` appears in starter templates and skins:** `config/soul_templates/galadriel.md` and `tower/edge_widget/skins/galadriel/` are built-in starter templates and UI skins shipped with the product.
- **Licensing of nested components:** Root [`LICENSE`](LICENSE) and [`tower/edge_widget/LICENSE`](tower/edge_widget/LICENSE) are MIT (`Copyright (c) 2026 Millenion AB`). Third-party dependencies and notices (including `pystray` LGPL-3.0) are documented in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
- **Ideas adapted from MemPalace:** the recall rules in the Palace Protocol (question-driven recall, short queries, quote drawers verbatim, an empty search is not absence, conflicts go to the knowledge graph's current fact) are adapted in our own words from MemPalace's recall protocol (`skills/mempalace-recall/SKILL.md`, MIT, by Milla Jovovich, Ben Sigman and the MemPalace contributors). The steady conversation capture (`harness/convo_capture.py`) follows the cadence of MemPalace's own hooks (`mempalace/hooks_cli.py`: every 15 human messages, plus a catch-up at session end). Neither is imported as a skill: they live in the body's own code, readable by its person.
