# Aedelgard

**A personal AI agent that runs on your own machine, remembers everything, and whose mind belongs to you.**

Your agent's memory, identity and values live on your computer, in an
[open, published format](https://github.com/aedelgard/aedelgard-mind-format). The model that
thinks with them is a rented part you can swap. If you leave, the mind leaves with you.

## What it does

- **Remembers verbatim.** A local memory palace (ChromaDB plus a temporal knowledge graph in
  SQLite) keeps every conversation, decision and log, searchable by meaning. Recall runs on
  your machine and costs no model tokens.
- **Works between conversations.** Scheduled tasks, a heartbeat, quiet reflection that curates
  its own memory, and a one-shot wake that resumes work across a restart.
- **Delegates coding safely.** The agent writes a spec and acceptance tests, a cheaper model
  writes the code in an OS sandbox, and the agent checks the tests and reviews the diff.
- **Uses the model you choose.** Anthropic by default, with slots for Gemini, OpenAI, Mistral,
  Berget, Nebius, a local model or any compatible endpoint.
- **Trusts extensions only when signed.** Extensions are `.aedext` packages with an author
  signature, a review countersignature and a catalogue with a recall list.
- **Keeps keys out of reach.** Provider keys live in a local keyring, never in chat, and a
  security adjudicator checks tool calls.

## Your mind is yours

- **Local first.** With your own provider key, the body talks to the provider directly.
  Aedelgard is not on the wire.
- **Sealed backup.** An optional Aedelgard key backs up the mind as an encrypted AEDMIND2
  envelope. There is no account, email or password, and the service stores no personal data.
  A lost key means a lost vault, by design.
- **Portable.** A mind is a zip archive with a plain-text export that can be read without any
  database library. The format is CC BY 4.0, so anyone can write a reader, a converter or a
  competing product.

## Install

**App:** download the installer for Windows (`.msix`), macOS (`.dmg`) or Linux
(`.AppImage`) from [aedelgard.com/download](https://aedelgard.com/download), open it, and
paste a provider key on the first-run screen. The interface opens at
`http://127.0.0.1:8080`.

**Docker:**

```bash
cp .env.example .env          # set AGENT_PROVIDER and your provider key
docker compose up -d --build
docker compose logs -f
```

**From source (Python):**

```bash
pip install -r requirements.txt
cp .env.example .env
python main.py
```

The web interface has no login and listens on localhost only. Do not expose port 8080 on a
public server without an authenticated proxy in front of it.

## Channels

The built-in chat window always works. Discord is available as an extension, and additional
channel extensions (Telegram, Slack, Signal, email) are planned.

## Status

Aedelgard is actively developed and ships often; see [docs/VERSIONS.md](docs/VERSIONS.md)
for how releases are numbered and [docs/THREE_BODIES.md](docs/THREE_BODIES.md) for the
three-platform packaging architecture. Running one mind across several machines at once is
under active design.

## Contributing & Governance

- [CONTRIBUTING.md](CONTRIBUTING.md) — local setup, repository map, and PR invariants
- [SECURITY.md](SECURITY.md) — security boundaries and private vulnerability reporting
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) — community standards
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) — dependency licenses (including `pystray` LGPL-3.0)

## Licence

MIT. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The mind format is published separately under CC BY 4.0.
