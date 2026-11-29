# Packaging — the body as a one-double-click app

This directory turns the body (this repo, run via `main.py`) into native, offline-first
installers. **It is not a fork.** The harness *is* the body; packaging is a launcher + a
bundled Python runtime + the embedding model, wrapping the localhost web app that already
exists (Tower UI on `127.0.0.1:8080`).

## The install ladder

| Tier | User does | Ships | Status |
|---|---|---|---|
| **0** | runs `summon_body.sh` / `docker compose up` | Docker + compose | ✅ done — developers |
| **1** | downloads `.AppImage` / `.dmg` / `.msi`, double-clicks | harness + bundled CPython + bundled embedding model; boots agent, opens browser to `127.0.0.1:8080`; first run = web key-paste screen | **← in progress** |
| **2** | same, but feels native | Tier 1 wrapped in Tauri (~3MB) — real window + tray | later |

## Locked decisions (2026-06-23)

1. **First-run key paste = a web screen at `/setup`**, not a native dialog. Consistent with
   "the body is a localhost web app." Zero new UI tech. The screen accepts EITHER an Aedelgard
   key (`aedk…`, one-key onboarding via the broker relay) OR a BYO provider key (Anthropic /
   Gemini). It writes config and boots the agent loop.
2. **Bundle the embedding model.** The palace uses ChromaDB's default ONNX `all-MiniLM-L6-v2`
   (~167 MB, normally cached at `~/.cache/chroma/onnx_models/`). We ship it inside the artifact
   and seed it into the user's data dir on first run, so the body is **offline-instant** — no
   network fetch to start thinking. Bigger download accepted; offline-first is the whole point.

## THREE BODIES, ONE MIND

The body ships as **three native vessels over one shared Mind** — Windows
(`.msix`), macOS (`.dmg`), and Linux (`.AppImage`). Every Shell wraps the SAME
Mind (`harness/` + `tower/` + `config/`, delivered by the S3 mind zip and
shadowing the frozen fallback at boot). **Read `docs/THREE_BODIES.md`** for the
canonical architecture, the normalization law, and the current parity state.

| Body | Shell dir | Release route | Signing |
|---|---|---|---|
| Windows `.msix` | `packaging/windows/` | **B** (SSM eSigner, ~$900) | Authenticode EV |
| macOS `.dmg` | `packaging/mac/` | **C** (GH Actions) | Developer ID + notarize |
| Linux `.AppImage` | `packaging/linux/` | **D** (GH Actions) | *none* — sha256 only |

### Why one recipe, three runners

PyInstaller **cannot cross-compile**. Each OS artifact must be built on its own OS:

- `.AppImage` → built on Linux (`packaging/linux/`, GH Actions `ubuntu` or the EC2 driver)
- `.dmg` → built on `macos-latest` (GitHub Actions)
- `.msi` → built on the EC2 signer box (SSM)

The Python spec (`packaging/common/aedelgard_body.spec`) is **identical across
all three**; only the outer wrapper differs. A change to that spec, or to
`packaging/common/shell.py`, is a **shared-Shell** change and fires **all three
lanes** — see `packaging/release.py::classify()` and `docs/THREE_BODIES.md`.

## What the bundle contains

- The full harness (`harness/`, `tower/`, `main.py`, `config/`, `assets/`).
- CPython runtime (PyInstaller frozen) — no system Python needed.
- All deps incl. `chromadb`, `onnxruntime`, `mempalace`, `anthropic`, the Gemini SDK.
- The 167 MB ONNX embedding model, under `packaging/common/onnx_models/`.
- A first-run launcher (`packaging/common/body_launch.py`) that:
  1. picks a per-user data dir (`$XDG_DATA_HOME/aedelgard` / `~/Library/Application Support/Aedelgard` / `%LOCALAPPDATA%\Aedelgard`),
  2. seeds the embedding model into Chroma's cache dir if absent,
  3. starts the agent + Tower,
  4. opens the browser to `127.0.0.1:8080` (which redirects to `/setup` until a key exists).

## Mind bucket hygiene

Every Mind zip is scanned for a small list of private strings (kept in
`packaging/forbidden_strings.txt`, release tooling that ships in no artifact)
before it is uploaded; any hit refuses the release outright — there is no force
flag. After both manifests are published, the deploy prunes the public bucket to
a retention window: the live Mind plus the `--keep` highest versions below it
stay for rollback, while older Minds, legacy overlay zips and `tmp/` objects go.
Only known key patterns are ever deleted; the manifests and unknown keys are
never touched, and a prune failure warns without failing the release.

Enable the private-name pre-commit hook: git config core.hooksPath packaging/hooks

## Build (Linux, here)

```bash
pip install pyinstaller
bash packaging/linux/build_appimage.sh
# → dist/Aedelgard-x86_64.AppImage   (or aarch64 on this box)
```
