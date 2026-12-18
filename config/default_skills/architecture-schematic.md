---
name: architecture-schematic
version: 1.4
origin: procedure
status: active
description: Create crisp Obsidian & Gold vector architectural diagrams — either embedded directly as zero-cost native ```svg schematics inside Mission documents (paired with obsidian-notarize) or rasterized to 2x high-DPI PNG via headless Playwright Chromium and verified with look().
---

# Skill: Architectural Schematic Rendering (`architecture-schematic`)

## Trigger
Whenever the operator, a documentation page, or a **Mission document** (`Mind -> Mission`, paired with `obsidian-notarize`) needs an architectural diagram, system flow, topology map, sequence diagram, or technical schematic containing text labels, file paths, or code pills.
- **Never** use diffusion image generation (`generate_image`) for technical diagrams containing text labels — diffusion models garble typography and invent false topology.
- **Companion Skill (`obsidian-notarize`):** Whenever sealing a Mission plan, spec, brief, decision, or audit via the `notarize` tool that benefits from a visual diagram, use **Mode A (Native Mission Vector Schematic)** below to embed a "free" zero-API-cost, zero-Playwright-spawn `<svg>` diagram directly in the notarized Markdown.

## Theme & Palette ("Obsidian & Gold")
- **Canvas:** `viewBox="0 0 960 520"` (for inline Mission schematics) or `1920px × 1180px` (for standalone 2× PNGs), background `#080c14` with subtle border `rgba(212,168,83,0.28)` and card surfaces `#0f1623` / `#131c2e`.
- **Typography:** System sans (`Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`) for headings/cards; monospace (`"JetBrains Mono", "Fira Code", monospace`) for paths, ports, and code pills.
- **Semantic Accents:**
  - **Sovereign Gold (`#d4a853` / fill `rgba(212,168,83,0.14)`):** Core Mind, Palace, Soul, and Cryptographic Seal boundaries.
  - **Cyan (`#38bdf8` / fill `rgba(56,189,248,0.14)`):** Tower UI, Signal Bar, Router, and HTTP/SSE surfaces.
  - **Emerald (`#34d399` / fill `rgba(52,211,153,0.14)`):** Verified artifacts, Sandboxed Worker Drone, and Local Keyring.
  - **Amber / Rose (`#fbbf24` / `#fb7185`):** External vendor boundaries, Cloud/S3 sync, or Security Adjudicator gates.

## Two Modes of Operation

### Mode A — "Free" Native Vector Schematics in Mission Documents (Primary for `Mind -> Mission`, paired with `obsidian-notarize`)
When authoring or updating a Mission document with the `notarize` tool, embed a self-contained `<svg>` directly inside a fenced ```` ```svg <Caption> ```` (or ```` ```schematic <Caption> ````) block in the Markdown `body`:

````markdown
```svg Router v3 & Pilot Container Topology
<svg viewBox="0 0 880 260" xmlns="http://www.w3.org/2000/svg">
  <rect width="880" height="260" rx="12" fill="#080c14" stroke="#d4a853" stroke-opacity="0.35"/>
  <!-- boxes, arrows, labels -->
</svg>
```
````

**Why Mode A is "free" in both cost and context:**
1. **Zero API & browser cost:** Tower's `Mind -> Mission` reader (`tower/static/signal-notarize.js`) natively parses ```` ```svg ```` / ```` ```schematic ```` blocks into live `<figure class="nv-schematic">` vector diagrams with caption headers.
2. **Immediate Conversation-Tip Compaction:** The moment `notarize` seals the document to `<data_root>/notarized/<heading>/<slug>.md`, the agent loop replaces the entire `body` (including the `<svg>` XML) at the un-cached tip of `messages[]` with a 1-line vault pointer before the next API call — so a 3,000-token SVG diagram costs **zero** prompt-cache history tokens on subsequent steps.

### Mode B — Standalone 2× High-DPI PNG Rasterization (for Chat / Discord / External Docs)
When the operator asks for a standalone PNG image in chat or for an external repository:
1. **Author HTML/CSS/SVG via `write_file`:** Write a self-contained `.svg` or `*schematic*.html` file (no external CDN fonts or scripts) with explicit `width: 1920px; height: 1180px`.
   - *Immediate Tip Compaction:* Just like `notarize`, when `write_file` succeeds on an `.svg`, `*schematic*.html`, or `*diagram*.html` file, the agent loop immediately compacts `input["content"]` at the conversation tip into `[SCHEMATIC WRITTEN -> <path> (<N> bytes) — canonical schematic on disk; use read_file to inspect]` so the raw SVG/HTML source never bloats `messages[]`.
2. **Rasterize at 2× via Headless Chromium (through `toolshed`):** The frozen body cannot import Playwright itself. If `toolshed(action="status")` does not list it, run `toolshed(action="install", packages="playwright")` and then `toolshed(action="install_browsers")`. After that, `python` in `run_shell` is the shed's Python and can run:
   ```python
   from playwright.sync_api import sync_playwright
   with sync_playwright() as p:
       browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
       page = browser.new_page(viewport={"width": 1920, "height": 1180}, device_scale_factor=2)
       page.goto(f"file://{html_path}", wait_until="load")
       page.screenshot(path=str(png_path), full_page=False)
       browser.close()
   ```
3. **Verify Visually with `look()`:** Call `look(path=str(png_path))` to inspect the rendered PNG with your own eyes and verify zero text clipping, zero overlapping connectors, and clean alignment before delivering.
