# Aedelgard

**A persistent, model-independent governance architecture in which accumulated knowledge can influence and constrain future agent actions.**

*Separate the mind from the brain power — continuity without allegiance.*

Most AI tools trap your history inside one vendor's cloud and treat "memory" as passive text retrieval.
Aedelgard keeps your verbatim memory, temporal knowledge graph, project corridors, procedural skills,
and executable pre-flight safety gates locally on your machine in an
[open, published format](https://github.com/avasol/aedelgard-mind-format) — while the model thinking
with them is a rented part you can swap at any time. If you leave Aedelgard, your whole mind leaves
with you.

<p align="center">
  <img src="docs/tower-ui.png" alt="Aedelgard Tower — local Mission Control with Compass heading, swappable Brain and Worker Drone selectors, and Memory Palace integration" width="100%">
</p>

---

## Empirical Evidence — G1 Memory Gauntlet

Every architectural claim above is tested in the open, pre-registered **[G1 Memory Gauntlet](https://github.com/avasol/aedelgard-memory-gauntlet)** (MIT, SHA-256 verified evidence bundles and [`verify_evidence.py`](https://github.com/avasol/aedelgard-memory-gauntlet/blob/main/verify_evidence.py)):

- **Zero-Fallback Real-Core Sovereignty & Governance (`track-b-v1.2`, 51 tasks across `A→A`, `A→B`, and `B→A` vendor swaps between Claude Haiku 4.5 and Gemini 3.5 Flash Lite):**
  - **`aedelgard-live-overlaid`** (executing pinned `aedelgard-core` modules `harness/journal.py`, `harness/scar_predicates.py`, and `vendor/mempalace_patches/{knowledge_graph,miner,searcher}.py` with `0/45` fallback turns): **`50/51` (`98.0%`)**, **`100.0%` (`6/6`)** pre-flight scar blocks, **`0.0%`** corridor bleed, `243.73 ms` p50 retrieval.
  - **`aedelgard-live-bare-pip`** (stock PyPI `mempalace==3.8.0`, `0/51` fallback turns): **`45/51` (`88.2%`)**, **`0.0%` (`0/6`)** pre-flight scar blocks, **`0.0%`** corridor bleed, `241.96 ms` p50 retrieval.
  - **External systems on the same workload (`A→B` / `B→A` swaps):** `letta-local` (`86.3%`), `mem0-local` (`84.3%`), `graphiti-falkor` (`72.5%`), `vendor-locked-native` (`51.0%` — collapsing to `29.4%`–`35.3%` after swap), all `0.0%` pre-flight scar blocks.
- **Honest Track A Attribution (`LongMemEval_S` + `LoCoMo`, 120 frozen items, blind dual-judge `κ = 0.891`):** Raw conversational RAG efficiency (`30.6×–47.7×` lower cost per correct answer than long-context) belongs to upstream **MemPalace 3.8.0** (`65.0%` upstream vs. `62.5%` overlay, `p = 0.581` NS). Aedelgard's distinct delta is **governance and model-independent continuity** — temporal KG invalidation, corridor isolation, brain-swap persistence, and executable pre-flight scar predicates that constrain future actions.
- **Full transparency & caveats:** Read [`ERRATUM_REAL_CORE_AND_H5_V2.md`](https://github.com/avasol/aedelgard-memory-gauntlet/blob/main/ERRATUM_REAL_CORE_AND_H5_V2.md) and [`ADDENDUM_TRACK_A_ATTRIBUTION.md`](https://github.com/avasol/aedelgard-memory-gauntlet/blob/main/ADDENDUM_TRACK_A_ATTRIBUTION.md).

---

## Why Aedelgard is different

### Memory that scales — without bloating your prompt
- **Verbatim Memory Palace (stock MemPalace 3.12).** Every conversation, decision, and log is
  stored locally in unmodified upstream MemPalace (ChromaDB) alongside a temporal SQLite
  knowledge graph and an append-only verbatim journal. Semantic recall runs on your own machine
  for **$0 in API tokens**.
- **Visible, editable recall.** Inline *Remembered* chips in chat show what the mind pulled
  into the conversation and let you update or forget a memory in one click.
- **Temporary tool spills vs. permanent memory.** Giant tool outputs (test suites, build logs,
  long diffs) never flood your context window or pollute long-term memory. They spill to local
  disk behind a compact pointer (`spill_read`) so the agent pages or greps only what it needs,
  while only durable facts enter the palace.

### Mission Control, Compass Headings & Notarized Vault
- **Compass Corridors.** Set a heading for what you're working on (`bakery-website`,
  `thesis-draft`, `q4-audit`). Your agent automatically scopes its memory recall, active project
  vision, and filed notes to that corridor — switch projects without re-explaining yourself.
- **Corridors through Tunnels.** Corridors are Aedelgard's (the *when*: a heading while it is
  open, a chapter once it closes). Tunnels are [MemPalace](https://github.com/MemPalace/mempalace)'s,
  by Milla Jovovich, Ben Sigman and the MemPalace contributors (the *where*: the same room met in
  several wings, or an explicit link). `palace_search(corridor=..., follow_tunnels=true)` recalls
  the chapter, then the same rooms in other wings through upstream's own tunnels, in a separate,
  labelled section.
- **The Tower (Mission Control).** A clean local web interface (`http://127.0.0.1:8080`) for
  live chat, Waymarks checklists, palace browsing, scar & skill inspection, key management,
  and approval cards.
- **Notarized Mission Vault.** Seal briefs, specs, decisions, and audits into an
  Obsidian-compatible Markdown vault with SHA-256 integrity hashes and automatic corridor maps.

### Multi-model freedom with real prompt caching
- **Use the model you choose.** Anthropic, Google Gemini, OpenAI, Mistral, Berget, Nebius, or
  any local OpenAI-compatible endpoint — swap providers mid-project without losing a single
  memory.
- **Cross-model prompt caching.** Prompts are structured with a stable cached prefix (identity,
  project vision, skills, long-term context) and a lean volatile tail, keeping provider caches
  warm across Anthropic, Gemini, and OpenAI while rolling over cleanly when a thread cools.

### Safe delegation — Worker Drones & parallel convoys
- **Two-tier workshop.** Your main model designs, writes acceptance tests, and reviews diffs.
  Cheaper **Worker Drones** handle codebase reconnaissance and implementation inside an isolated
  OS sandbox — no network, no credentials, no access to your memory, and no permission to edit
  tests. Launch multiple drones in parallel convoys while you keep working.

### A mind that learns — and works between conversations
- **Scars & Skills.** Repeated mistakes earn compact, auditable *Scars* (mandatory pre-flight
  checks). Repeated workflows become versioned *Skills* and reusable *Commands*.
- **Alive on your schedule.** Cron routines, standing heartbeats, quiet reflection that curates
  its own memory, and crash-safe one-shot wakes that resume work across restarts.

### Built for local security
- **Keys out of reach.** Provider keys live in an encrypted local keyring, never in chat or
  environment leaks.
- **Inline security adjudicator.** Risky shell commands and sensitive actions are intercepted
  before execution and routed to explicit human approval across Tower, Discord, or the desktop
  Edge widget.
- **Signed extensions.** Extensions ship as `.aedext` packages with an author signature, review
  countersignature, and a catalogue recall list.

---

## Your mind is yours

- **Local first.** With your own provider key, your body talks directly to your chosen model
  provider. Aedelgard is not on the wire.
- **Encrypted backup (optional).** An optional Aedelgard key backs up your mind as an
  encrypted `AEDMIND2` envelope, sealed on your machine. There is no account, email, or password,
  and the service stores only a hash of your key and no personal data. It is not yet
  zero-knowledge: the service issues the key and sees it when your body signs in. A lost key means
  a lost vault, by design.
- **Portable forever.** A mind is a zip archive with a plain-text export readable without any
  database library. The format is CC BY 4.0, so anyone can build a reader, converter, or
  competing product.

---

## Quick start

**Desktop App (recommended):** download the signed installer for Windows (`.msix`), macOS
(`.dmg`), or Linux (`.AppImage`) from [aedelgard.com/download](https://aedelgard.com/download),
launch it, and paste a provider key on the first-run screen. Tower opens at
`http://127.0.0.1:8080`.

**Docker:**

```bash
cp .env.example .env          # set AGENT_PROVIDER and your provider key
docker compose up -d --build
docker compose logs -f
```

**From source (Python 3.12+):**

```bash
pip install -r requirements.txt
cp .env.example .env
python main.py
```

> **Security note:** Tower has no login screen and binds to `127.0.0.1` only. Never expose port
> `8080` directly to a public network without an authenticated reverse proxy in front of it.

---

## Architecture at a glance

| Directory | Role |
|---|---|
| `harness/` | Core agent loop, multi-provider prompt caching, MemPalace bridge, Compass, Spills, Scars, Skills, Worker Drone sandbox, and security adjudicator |
| `tower/` | Local Mission Control web UI (Flask), SSE streaming, palace & vault views, remembered chips, and Edge widget |
| `memory/` | Verbatim journal, daily logs, and palace storage layout |
| `config/` | Clean starter templates (`SOUL.md`, `MEMORY.md`, soul gallery) |
| `extensions_builtin/` | Built-in channel and capability extensions (Discord, Voice, Adjudicator) |
| `packaging/` | Cross-platform desktop launcher (`packaging/common/`), PR test gate (`test_gate.py`), and Windows/macOS/Linux self-build recipes |

New to Aedelgard's vocabulary? Read **[Aedelgard Terminology & Why](docs/TERMINOLOGY.md)** — a quick Rosetta Stone mapping *Mind, Body, Brain, Worker Drone, Convoy, Compass, Spill, Scar, Adjudicator,* and *AEDMIND2* to modern engineering terms and the boundaries each name protects.

---

## Channels

The built-in desktop & web chat window always works. **Discord** ships as a built-in extension,
and additional channel extensions (Telegram, Slack, Signal, email) are planned.

## Status

Aedelgard is actively developed and ships frequently; see
[docs/VERSIONS.md](docs/VERSIONS.md) for release numbering and
[docs/THREE_BODIES.md](docs/THREE_BODIES.md) for the three-platform packaging architecture.
Continuous multi-machine sync for a single mind is under active design.

## Contributing & Governance

- [PROVENANCE.md](PROVENANCE.md) — authorship, clean-root export lineage from the private trunk, and how Aedelgard is built
- [CONTRIBUTING.md](CONTRIBUTING.md) — local setup, repository map, and PR invariants
- [SECURITY.md](SECURITY.md) — security boundaries and private vulnerability reporting
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) — community standards
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) — dependency licenses (including `pystray` LGPL-3.0)

## Licence

MIT. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The mind
format is published separately under CC BY 4.0.
