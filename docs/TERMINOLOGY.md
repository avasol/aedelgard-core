# Aedelgard Terminology & Why

Aedelgard uses a handful of distinctive names — **Mind**, **Body**, **Brain**, **Worker Drone**, **Compass**, **Spill**, **Scar**. They are not decorative lore. Each word is chosen to mark a **real architectural boundary** that conventional AI jargon blurs together.

When people say *"the AI"* or *"the agent"*, they collapse the LLM weights, the runtime process, the user's memory, and the sub-agents into one fuzzy noun — and end up with architectures where switching models wipes your history or a cheap coding helper has your API keys. Clear names keep the boundaries sharp.

---

## Quick Rosetta Stone

| Aedelgard Term | Modern Engineering Equivalent | The Boundary It Protects |
| --- | --- | --- |
| **Mind** | Persistent agent state (memory, soul, skills, scars, journal) | Outlives any model, machine, or vendor |
| **Brain** | Stateless LLM provider/model (`Anthropic`, `Gemini`, `OpenAI`, …) | Swappable inference engine — never owns your state |
| **Body** | Local runtime & OS host process (`harness/` + `tower/`) | Executes tools, holds keys locally, enforces safety |
| **Shell** | Frozen native desktop wrapper (`.msix` / `.dmg` / `.AppImage`) | Signed OS binary; updates separately from the Python Mind |
| **The Tower** | Localhost web UI & Mission Control (`127.0.0.1:8080`) | Control plane for chat, memory, keys, drones, and approvals |
| **Memory Palace & Drawers** | Local vector store (ChromaDB) + temporal SQLite KG | Verbatim `$0` local semantic recall, never locked in a cloud |
| **Journal** | Append-only JSONL conversation log | Exact verbatim wording; survives context trims & rollovers |
| **Compass & Corridor** | Project-scoped context & memory namespace | Scopes prompt prefix, recall, and filing to one active focus |
| **Tool Spill** | Ephemeral local overflow buffer (`spill_read`) | Keeps giant tool outputs out of the prompt and out of permanent memory |
| **Notarized Mission Vault** | SHA-256-sealed Markdown knowledge base (Obsidian-ready) | Canonical specs, decisions, and briefs compacted out of chat |
| **Worker Drone** | Sandboxed, zero-secret sub-agent on a cheaper model | Untrusted labour: no network, no keys, no memory, cannot edit tests |
| **Convoy** | Parallel fan-out of 1-file Worker Drones | Batch execution with a single wake when the whole fleet finishes |
| **Waymarks** | Live per-turn checklist (`plan` tool) | Ephemeral turn progress; honest about what was actually reached |
| **Scar** | Compound-failure guard rule (`trigger → mandatory check`) | Turns repeated operational wounds into permanent pre-flight gates |
| **Skill** | Versioned procedural playbook (`skills/*.md`) | Repeatable runbooks with success criteria and rollback |
| **Adjudicator & Veil** | Inline tool-call policy gate + secret redactor | Inspects risky commands before execution; scrubs secrets from logs |
| **Keyring** | Encrypted local secret store (`local-keyring.enc`) | Credentials stay on disk, never in chat or cloud secret stores |
| **Crier** | Built-in release notes & changelog surface | Shows what changed on your own machine after an update |
| **AEDMIND2** | Client-side encrypted mind archive format (CC BY 4.0) | Encrypted backup & full portability — your exit door |

---

## 1. The Core Split — Mind, Brain, Body, Shell

### **Mind** *(not "chat history" or "agent config")*
* **Modern equivalent:** Your agent's durable state — memory palace, temporal knowledge graph, verbatim journal, soul/persona, skills, scars, and notarized documents.
* **Why we call it a Mind:** Calling it *"chat history"* treats continuity as disposable logs; calling it *"the model"* confuses your accumulated life with a vendor's weights. In Aedelgard, the **Mind** is the thing that accumulates day by day on your disk. You can back it up, inspect it as plain files, move it to a new machine, or walk away from Aedelgard altogether — and the Mind comes with you intact.

### **Brain** *(not "the AI")*
* **Modern equivalent:** The remote or local LLM endpoint doing inference right now (Claude, Gemini, GPT, Mistral, Nebius, Ollama, etc.).
* **Why we call it a Brain:** A Brain is **rented weather**. It thinks, but it does not own who the agent is. Naming the LLM the *Brain* instead of *the agent* enforces a hard engineering rule: swapping from Anthropic to Gemini or a local model is a one-click runtime change, never a migration or a memory wipe.

### **Body** *(not "backend" or "daemon")*
* **Modern equivalent:** The local Python runtime (`main.py`, `harness/`, `tower/`) running on your machine.
* **Why we call it a Body:** A Mind needs hands, eyes, and boundaries to act in the world. The **Body** holds the local keyring, executes tools, runs scheduled heartbeats, enforces the security adjudicator, and talks directly to your chosen provider. One Mind can move between Bodies (a laptop, a desktop, a home server) without losing itself.

### **Shell** *(not "installer")*
* **Modern equivalent:** The signed native package (`.msix` on Windows, `.dmg` on macOS, `.AppImage` on Linux) bundling Python, PyWebView, and the system tray.
* **Why we call it a Shell:** The Shell rarely needs to change, while the Python harness and UI evolve rapidly. Splitting **Shell** from **Mind** lets the app ship fast, tiny Python updates cleanly without forcing a full OS installer rebuild every day.

---

## 2. Memory & Context — Palace, Journal, Compass, Spill, Vault

### **Memory Palace & Drawers** *(not "RAG" or "vector DB")*
* **Modern equivalent:** Local ChromaDB embeddings paired with a temporal SQLite Knowledge Graph (`subject — predicate — object` with `valid_from` / `valid_to`).
* **Why we call it a Memory Palace:** Classic RAG treats memory as a flat pile of anonymous chunks. A **Palace** is deliberately organized into **wings**, **rooms**, **halls**, and **corridors**, where individual facts are **drawers** that can be *filed*, *superseded* (corrected with history kept), or *retired* (deliberately forgotten with an audit trail). Recall runs locally at `$0` token cost.

### **Journal** *(not "transcript")*
* **Modern equivalent:** Append-only daily JSONL files (`memory/journal/YYYY-MM-DD.jsonl`) queried by `journal_find`.
* **Why we call it a Journal:** The Palace is for *meaning* (semantic recall); the **Journal** is for *the exact word*. Even when a long conversation rolls over to a fresh context window to keep prompt caching fast and cheap, every single word remains verbatim on disk.

### **Compass & Corridor** *(not "workspace" or "project tag")*
* **Modern equivalent:** Active project focus that swaps prompt-scoped context and tags new memories (`corridor=<slug>`).
* **Why we call it a Compass:** A workspace is a static folder; a **Compass** is a *heading* — what matters right now and what "done" looks like. Setting a heading opens a **Corridor** in the Memory Palace so recall automatically scopes to that project first, and clearing the Compass closes the corridor while keeping everything walked under it searchable forever.

### **Tool Spill** *(not "truncation" or "RAG cache")*
* **Modern equivalent:** Local ephemeral overflow files (`spill_read(id, offset, length, find)`) for oversized tool outputs.
* **Why we call it a Spill:** A 50 KB stack trace, directory listing, or build log does **not** belong inside your active prompt window (where it burns tokens on every subsequent turn) — and it does **not** belong in your permanent Memory Palace either. A **Spill** keeps noisy, temporary raw output on disk for the moment you need to page or grep it, cleanly separating *scratch noise* from *durable memory*.

### **Notarized Mission Vault** *(not "docs folder")*
* **Modern equivalent:** Obsidian-compatible Markdown files (`notarized/<heading>/<slug>.md`) with YAML frontmatter, wikilinks, and a SHA-256 content seal.
* **Why we call it Notarized:** When a spec, architectural decision, or audit is finalized, `notarize` seals the canonical Markdown to disk and compacts the conversation tip to a tiny pointer. You get a clean, browsable Obsidian vault instead of losing decisions inside scrolling chat.

---

## 3. Delegation & Execution — Worker Drone, Convoy, Waymarks, Scars, Skills

### **Worker Drone** *(not "sub-agent" or "cheap LLM")*
* **Modern equivalent:** A cheaper coding model running in an isolated OS sandbox (`drone_dispatch` for builds, `drone_footwork` for read-only codebase reconnaissance).
* **Why we call it a Worker Drone — and not just "another LLM":** Calling it a "sub-agent" implies it shares your trust, context, or authority. A **Worker Drone** explicitly does **not**. It is **untrusted, disposable labour** with hard structural boundaries:
  1. **Zero secrets & zero network** — it cannot see your keyring, your credentials, or the internet.
  2. **Zero memory** — it never sees your personal Memory Palace, soul, or private history.
  3. **Protected tests** — the main Brain writes the spec and acceptance tests *first*; the Drone edits a sandboxed copy and is **mechanically forbidden from editing test files**.
  4. **Patch, never push** — the Drone returns a diff and verdict; the main Brain reviews the diff on a clean checkout and owns everything that ships.

### **Convoy** *(not "async batch")*
* **Modern equivalent:** Multiple 1-file Worker Drones dispatched in parallel under a shared group name.
* **Why we call it a Convoy:** Instead of serializing five independent edits or polling in a loop, you dispatch N parallel Workers as one **Convoy** and let go — the Body wakes the Mind once when the last Drone returns.

### **Waymarks** *(not "todo list")*
* **Modern equivalent:** Per-turn live checklist (`plan` tool) rendered in The Tower while the agent works.
* **Why we call it Waymarks:** A todo list implies a backlog that lingers forever. **Waymarks** are strictly ephemeral markers for *this turn's* journey — checked off as each step lands, and left visibly unchecked if a step wasn't reached, so progress stays truthful rather than theatrical.

### **Scars & Skills** *(not "system prompt rules" or "prompts")*
* **Modern equivalent:**
  * **Scar:** A one-line operational gate (`trigger → mandatory check`) earned after a failure class repeats, hard-capped at 12 so the prompt never rots.
  * **Skill:** A versioned Markdown playbook (`skills/*.md`) with concrete success criteria, forbidden actions, and rollback steps.
* **Why we call them Scars & Skills:** Anyone can dump 400 lines of "always remember to..." into a system prompt until the model ignores all of it. A **Scar** is *earned* by real failure and carries provenance; a **Skill** is *procedural memory* — created once a nontrivial workflow repeats, and updated whenever reality drifts.
* **Repo-Portable Scars (`.aedelgard/scars.md`):** Any Git repository can ship up to 12 incident-backed engineering scars in `.aedelgard/scars.md` (~400 tokens). Aedelgard loads and sanitizes them automatically into Worker Drone `brief["avoid"]` gates whenever a drone works in that repo — so both humans and AI agents inherit the repo's real landmines without prompt bloat.

---

## 4. Interface & Safety — The Tower, Adjudicator, Veil, Keyring, Crier, AEDMIND2

### **The Tower** *(not "dashboard")*
* **Modern equivalent:** The local Flask + WebView UI at `http://127.0.0.1:8080`.
* **Why we call it The Tower:** It is your vantage point over the whole system — live conversation, Compass heading, Brain & Worker Drone selectors, Memory Palace inspector, Notarized Mission Vault, approval cards, and local keyring — bound strictly to loopback (`127.0.0.1`) with zero cloud login.

### **Adjudicator & Veil** *(not "guardrails")*
* **Modern equivalent:**
  * **Adjudicator:** Inline security policy gate that evaluates shell/tool calls before execution (green runs, yellow notifies, red pauses for explicit human approval across Tower or Discord).
  * **Veil:** Automatic secret redaction (`harness/redact.py`) that scrubs tokens, API keys, and auth headers before text hits logs, traces, or UI streams.
* **Why we call them Adjudicator & Veil:** "Guardrails" usually means fuzzy LLM-side refusal training. The **Adjudicator** is deterministic, code-level enforcement in the Body; the **Veil** is a mechanical redaction layer so secrets never leak by accident.

### **Keyring** *(not "`.env` secrets" or "vault service")*
* **Modern equivalent:** Local encrypted credential store (`local-keyring.enc`).
* **Why we call it a Keyring:** Your keys live in your pocket on your own machine, never pasted into chat history and never dependent on a cloud secret manager.

### **Crier** *(not "toast notification")*
* **Modern equivalent:** Built-in release notes & changelog tracker (`harness/crier.py`, `packaging/common/whatsnew.json`).
* **Why we call it the Crier:** When your Body updates, the Crier announces what actually changed on *your* machine — tied to the real installed version, not marketing copy from a server.

### **AEDMIND2** *(not "cloud sync")*
* **Modern equivalent:** Client-side authenticated encrypted archive format (published separately under CC BY 4.0 at [avasol/aedelgard-mind-format](https://github.com/avasol/aedelgard-mind-format)).
* **Why we call it AEDMIND2:** Naming the format explicitly makes it a **contract**, not an implementation detail. Any third party can write a reader, exporter, or rival client — because a Mind that can leave is the only kind worth keeping.

### **MindAgent** *(class name; formerly `GaladrielAgent`)*
* **Modern equivalent:** The stateful conversational runtime class in `harness/agent.py`.
* **Why we call it `MindAgent`:** In `v1.28.169-mind` the class was renamed from `GaladrielAgent` (the original private harness name) to `MindAgent` so the open core names the architectural role rather than a single persona. A one-line backwards-compatibility alias (`GaladrielAgent = MindAgent`) remains in `harness/agent.py` for existing callers and tests.
