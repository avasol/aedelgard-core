# VERSIONS — the two namespaces

*Sealed 2026-09-23. Read this before numbering ANY release. It exists because a
reasonable-looking Mind number can be silently refused by the regression guard
— a trap found during the build-chain rationalization.*

---

## The two namespaces

Aedelgard has **two independent version streams**, and they must never be
crossed. Confusing them is the one numbering mistake the tooling will not warn
you about gracefully.

| Stream | Scheme | Examples | What it versions | Tag form |
|---|---|---|---|---|
| **SHELL** | `0.x.y` | `v0.25.29`, `v0.26.1` | A **body's frozen launcher** (the PyInstaller bundle + native wrapper). One per platform: Windows `.msix`, macOS `.dmg`, Linux `.AppImage`. | `v0.26.1` |
| **MIND** | `1.27.x-mind` | `v1.27.0-mind` … `v1.27.4-mind` | The **shared Mind** (`harness/` + `tower/` + `config/` + `main.py`) delivered as one S3 zip every body pulls at boot. | `v1.27.4-mind` |

**The rule, in one line:** the Shell is `0.x.y`; the Mind is `1.27.x-mind`; never
number one on the other's scheme.

## Why they are different numbers, on purpose

- A **Shell** changes rarely — only when the frozen launcher or its bundled
  dependencies change (the billed-signature events: ≈ $6 each; ~$900 was the whole of July 2026). Its number tracks the
  body's own history.
- A **Mind** changes often — every UI fix, every harness improvement. It is the
  cheap, universal lever: one zip reaches all three bodies at zero signing cost.
  Its number tracks the mind's own history.

They are two clocks. That is correct and intentional — **they are allowed to
disagree**, and usually will. `THREE_BODIES.md`'s parity table shows both,
per body.

## The trap (why this file exists)

The Mind deploy (`packaging/deploy_mind_zip.py`) refuses to publish a version
that is not strictly GREATER than the live one (`version_key(candidate) >
version_key(live)`) — a correct guard against regressions. But:

```
live Mind   = 1.27.4-mind      -> version_key = (1, 27, 4)
candidate   = 0.27.0-mind      -> version_key = (0, 27, 0)   ← Shell scheme!
=> REFUSED (silently, from the author's point of view)
```

A Mind numbered `0.27.0-mind` — which *looks* natural if you are following the
Shell's `0.26.1` — is **blocked**, because `(0,27,0) < (1,27,4)`. The guard is
right; the numbering was wrong. **Number Minds on the Mind scheme.**

### History of the jump

The Mind lineage moved from the Shell-like `0.25.x-mind` to `1.27.x-mind`
(2026-09-21) to align with the Galadriel harness lineage — the Mind *is* the
harness, and the harness was at 1.27. That jump is intentional and durable:
**Mind stays on `1.27.x-mind` until the harness itself advances.**

## The older `v1.25.0` / `v1.26.0` tags

These predate the current split (Galadriel-era tags that landed in this repo's
history). They are **not** a third current namespace — they are ancestors.
Ignore them when numbering; they are preserved for lineage only.

## Checklist before you number a release

1. **Changing the shared Mind** (`harness/`, `tower/`, `config/`, `main.py`,
   and the Mind-side `packaging/common/*` launcher files)? → Mind scheme,
   `1.27.<next>-mind`. Verify: `python3 packaging/release.py --from <last> --to HEAD`.
2. **Changing a body's Shell** (`packaging/windows|mac|linux/**`, the shared
   `.spec`, `requirements.txt`)? → Shell scheme, `0.<next>.0` (or a patch on the
   current Shell line). The gate will fire that body's lane.
3. **Both?** → One tag; the gate fires the Mind zip AND the affected Shell lanes.
4. **Not sure which stream your change belongs to?** Ask `classify()` — it is
   the machine-readable answer, and the run output names the bodies.
5. After publishing, run `packaging/verify_publication.py` — it confirms the
   live artifacts, hashes, and Mind manifest still agree with what we claim.
