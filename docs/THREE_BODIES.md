# THE THREE BODIES — one mind, three vessels

*Sealed 2026-09-23 by design: "It needs to be absolutely clear
that we are working with THREE different bodies in Aedelgard and that changes
are normalized between all three."*

This is the canonical reference. If any code, comment, doc, or release decision
implies fewer than three bodies, that thing is wrong and gets fixed.

---

## The architecture in one line

**ONE MIND, THREE BODIES.** The Mind (`harness/` + `tower/` + `config/` +
`main.py`) is identical everywhere and is delivered as a single S3 bundle. Each
body is a native *Shell* — a frozen launcher wrapping that same Mind for one OS.

```
                    ┌─────────────────────────────────────┐
                    │        THE MIND (one)               │
                    │  harness/ · tower/ · config/        │
                    │  → s3://aedelgard-minds/mind-*.zip  │
                    │    (pulled at boot by every body)   │
                    └───────────┬─────────┬───────────────┘
                                │         │
          ┌─────────────────────┼─────────┼─────────────────────┐
          ▼                     ▼         ▼                     ▼
   ┌─────────────┐      ┌─────────────┐  ┌─────────────┐
   │  WINDOWS    │      │   macOS     │  │   LINUX     │
   │  .msix      │      │   .dmg      │  │  .AppImage  │
   │  EV-signed  │      │ notarized   │  │  unsigned   │
   │  Route B    │      │  Route C    │  │  Route D    │
   └─────────────┘      └─────────────┘  └─────────────┘
        (each Shell also carries a FALLBACK copy of the Mind;
         the fetched Mind SHADOWS it at runtime)
```

| Body | Artifact | Shell dir | Route | Signing | Trust story |
|---|---|---|---|---|---|
| **Windows** | `Aedelgard-Body.msix` | `packaging/windows/` | **B** | Authenticode EV (SSL.com eSigner, EC2 signer box) | Code signature |
| **macOS** | `Aedelgard-Body-{arm64,x86_64}.dmg` | `packaging/mac/` | **C** | Developer ID + notarize + staple (GH Actions) | Gatekeeper accept |
| **Linux** | `Aedelgard-Body-x86_64.AppImage` | `packaging/linux/` | **D** | *none* | **sha256 only** |

Why the signing differs: Windows has Authenticode, Apple has its own CA (so
notarization is mandatory), and desktop Linux has **no central signing
authority at all** — the checksum is its whole integrity story, and we say so
plainly on `/checksums`.

---

## How a change normalizes across the three

Every change is classified by `packaging/release.py::classify()` into a **set of
lanes** — never a single route — so a change reaches *every body it can affect*
and *no body it cannot*:

| What changed | Bodies rebuilt | Why |
|---|---|---|
| `harness/`, `tower/`, `config/`, `main.py` | **A** (all three, live) | Mind-only: S3 zip; installed bodies pull it at boot. Zero signing. |
| `packaging/windows/**` | **B** | Windows Shell only. |
| `packaging/mac/**` | **C** | macOS Shell only. |
| `packaging/linux/**` | **D** | Linux Shell only. |
| `packaging/common/shell.py`, `packaging/common/aedelgard_body.spec` | **B + C + D** | **SHARED Shell** — all three run it. |
| `requirements.txt`, `Dockerfile` | **B + C + D** | A dependency change lands in every frozen Shell. |
| anything unrecognized | **B + C + D** | Conservative = *every* body, never a silent skip. |

**The normalization law:** a shared-Shell change fires all three by
construction. No body may ship a stale Shell because another body's lane
happened to run.

### Two mechanisms make "one Mind" real at runtime

1. **The fetched Mind shadows the frozen one.** Every Shell calls
   `_update_mind()` at boot (`packaging/common/shell.py`): it fetches
   `manifest.json` from S3, and if the Mind there is newer, downloads +
   sha256-verifies + atomically swaps it into `<data_dir>/mind/`, then inserts
   that at `sys.path[0]`. So a Mind fix reaches an **already-installed** body of
   any platform on restart — no re-download, no signature.
2. **The Tower honors `TOWER_DIR`.** `tower/app.py::create_tower` loads
   templates from `TOWER_DIR` (set by `body_launch.py` to the fetched Mind's
   `tower/`), so UI fixes ride the Mind too — not the frozen bundle.

This is why a UI fix (e.g. the Palantír-wired setup wizard, or the top/bottom
nav) ships as **Route A** and lands on Windows, macOS, and Linux at once.

---

## The rules (non-negotiable)

1. **Never assume one body.** Any release reasoning must name which of the
   three it covers. "Shipped" without a body is meaningless.
2. **A change to shared code fires all three.** `shell.py`, the shared `.spec`,
   `requirements.txt` → B + C + D. Not "whichever is convenient."
3. **A change to one body's Shell fires only that body's lane.** Never let a
   mac/linux change reach the Windows signer (~$900 unnecessarily) or vice versa.
4. **Mind changes are the cheap, universal lever.** Prefer delivering a fix in
   the Mind (Route A) when it can live there — it reaches all three live at zero
   signing cost. Only Shell changes require per-body rebuilds.
5. **Parity is the goal; divergence needs a named reason.** Where a body
   genuinely cannot do something (e.g. Linux has no signing authority), say so
   honestly on the surface that states the promise — never paper over it.

---

## Verification (how you know the three are in step)

- **The gate is the chart.** `python3 packaging/release.py --from <ref> --to <ref>`
  prints every lane a change fires. Read the "Bodies to rebuild" line.
- **Tests pin the law.** `tests/test_release_gate.py` asserts a mac change never
  fires the signer, a Linux change never fires the signer, and a shared-Shell
  change fires all three.
- **The live Mind version is one number for all three.**
  `https://aedelgard-minds.s3.eu-north-1.amazonaws.com/manifest.json` — the same
  `version` every body pulls. If two bodies report different Mind versions, a
  body is stale: reconcile before claiming parity.

---

## Current parity state (update as it moves)

| Body | Shell version | Mind delivered | Native window + tray | Autostart | Notes |
|---|---|---|---|---|---|
| Windows | 0.28.3 | pulls live Mind | ✅ (requirements win32 markers) | ✅ logon task | MSIX signed; dedicated EC2 signer |
| macOS | 0.28.3 | pulls live Mind | ✅ (installed in mac workflow) | ✅ LaunchAgent | arm64 + x86_64 notarized; `/download` card live |
| Linux | 0.28.3 | pulls live Mind | ✅ (installed in linux workflow) | ✅ XDG autostart | AppImage; unsigned; sha256 on `/checksums` |

*Live Mind as of 2026-11-30: `1.28.156-mind` — the SAME version all three pull.*

> **This line is checked, not remembered.** `packaging/verify_publication.py`
> re-reads the live S3 manifest and fails if this number disagrees with what is
> actually served. Keep them in step; the detector will tell you when they slip.

### The MAYA reading (why it is built this way)

Raymond Loewy's principle — **Most Advanced, Yet Acceptable** — has a Double
Rule: *radically new → make it familiar; deeply familiar → make it surprising.*
Applied to three bodies:

- **The familiar layer is identical.** Same Mind, same chat, same screens, same
  gestures on all three. A body is *supposed* to feel the same everywhere — that
  sameness is the trust, not a limitation.
- **The surprising layer is the mind itself** (persistent memory, palace,
  portability) — advanced, but anchored in a familiar shell.
- **Bridging respects the platform idiom without leaking into UX.** Each body
  uses its OS's native idiom where one exists (logon task / LaunchAgent / XDG
  autostart; WebView2 / WKWebView / GTK-WebKit) — but the *user-facing behaviour
  is the same*: it starts at login, it shows a window, clicking again raises it.

### Known divergences (named, not hidden)

- **Signing** — Windows (EV), macOS (notarized), Linux (none; sha256 only).
  A platform fact, not a defect: desktop Linux has no signing authority.
- **Native window deps** — declared per-lane because `requirements.txt` is a
  Windows-eSigner trigger (editing it buys a ~$900 signature). macOS and Linux
  install pywebview/pystray/pillow + their OS backend in their own workflows.
- **Window raise** — Windows is native; macOS uses `osascript`, Linux tries
  `wmctrl`/`xdotool`. When the tool is absent it degrades to opening the
  browser, never an error.

All three are guarded by `tests/test_three_bodies_parity.py` (13 tests): the
roster, the normalization law, each lane's runner, the native-window stack per
lane, the three autostart surfaces, XDG-entry correctness, user-removal
sovereignty, and the AppImage self-exec resolver.
