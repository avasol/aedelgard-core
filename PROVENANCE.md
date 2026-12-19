# Provenance

**Aedelgard Core** is produced and copyrighted by **Millenion AB** (Sweden) and released under the [MIT License](LICENSE).

## How this repository is published

`avasol/aedelgard-core` is a clean-root public export of Millenion AB's private development trunk (`aedelgard-body`, 1,800+ commits). We publish a squashed export rather than the raw trunk history for one reason: early trunk commits contained local machine paths, private operational notes, and release-signing choreography that do not belong in a public repository.

- **Initial public export tag:** `v1.28.153-mind` (source trunk commit `7c778c7`, exported `2026-11-29`).
- `v1.28.177-mind` — Source-Commit: 509d65406088c06ccfd09af6b86fb7705ed31112
- `v1.28.178-mind` — Source-Commit: eeb8c38df99b53d9ce219bae6521add7662d3a91
- `v1.28.179-mind` — Source-Commit: 6ab0c8ec2e4cdf906b88b07894039b6d8b3a6490
- `v1.28.180-mind` — Source-Commit: 5a62288e0df116b115d119ce41ad676d3e6a1f15
- `v1.28.181-mind` — Source-Commit: e81a03c1f504c07ffe39356189e118c0cf57805b
- `v1.28.182-mind` — Source-Commit: dc2b4d314c1c10fc55ce6f2948d36013260dcae5
- `v1.28.183-mind` — Source-Commit: 94af97fcf9e49288832c0ec05d18902e9d3ba9bd
- `v1.28.185-mind` — Source-Commit: 2e571cc98515c428d75123fe39fdca61f123192e (runtime `v1.28.185-mind` @ `2b16186` + S004 test-hygiene scrub `2e571cc`; includes `1.28.184-mind`)
- `v1.28.186-mind` — Source-Commit: 2c0125244f5dc87009307e306dbb48f755adc5a4
- `v1.28.187-mind` — Source-Commit: c4d0f1adc9d1479cb52e5f7d46b3f328672295cc
- `v1.28.188-mind` — Source-Commit: 91a2a510799dbca31ebbf976efb3120acb74a132
- `v1.28.189-mind` — Source-Commit: 6ebdc9ef6cecda7f3fc4d965b25baaeca4b4afef
- `v1.28.190-mind` — Source-Commit: 6a6c99fad45839d946597b420c3986ba1039509f
- `v1.28.191-mind` — Source-Commit: c467d03d04b09907238fd09c52ba6852cbdb7665
- `v1.28.192-mind` — Source-Commit: 332fe9c2c53a81cacf8e401f6ef740ed2a5f839e
- `v1.28.193-mind` — Source-Commit: efee23b74e0285862ddd162a2272b18110891b06
- `v1.30.0-mind` — Source-Commit: 96133efcc3c11139c3969546754edb5f9a3f92e2 (runtime `v0.30.0` / `1.30.0-mind` @ `fa3264f` + self-contained test fix `96133ef`; includes `v0.29.0` / `1.29.0-mind`)
- `v1.30.1-mind` — Source-Commit: c8c0427687de7d9aac7949757b33021b9d633731
- `v1.30.2-mind` — Source-Commit: a6c84d2a131272523392ca088083b5d2dc617eac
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
