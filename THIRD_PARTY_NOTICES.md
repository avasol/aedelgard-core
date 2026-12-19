# Third-Party Notices

Aedelgard Body is licensed under the MIT License (see [LICENSE](LICENSE)).
The packaged builds and source tree depend on third-party open-source software,
summarized below.

## LGPL-3.0 Notice (`pystray`)

Windows builds (and optional desktop tray builds) use **`pystray`** for system
tray integration (`packaging/common/body_launch.py`), licensed under the **GNU
Lesser General Public License v3.0 (LGPL-3.0)**:

- **Project:** `pystray` — <https://github.com/moses-palmer/pystray>
- **License:** LGPL-3.0-or-later (<https://www.gnu.org/licenses/lgpl-3.0.html>)
- **Source & Replacement:** Aedelgard imports `pystray` unmodified from PyPI
  (`requirements.txt` / `packaging/shell_locks/`). Users building from source
  may substitute any compatible version of `pystray` directly via `pip` and
  rebuild the launcher or frozen bundle using the build scripts in `packaging/`.

## Direct Python Dependencies (`requirements.txt`)

| Package | License | Purpose |
|---|---|---|
| `anthropic` | MIT | Anthropic model provider client |
| `httpx` | BSD-3-Clause | HTTP client for provider and broker calls |
| `discord.py` | MIT | Optional Discord channel extension |
| `Flask` | BSD-3-Clause | Local loopback Tower web interface (`127.0.0.1:8080`) |
| `python-dotenv` | BSD-3-Clause | Local `.env` configuration loader |
| `mempalace` (`3.12.0`) | MIT | Local semantic memory palace & temporal knowledge graph: upstream MemPalace by Milla Jovovich, Ben Sigman and the MemPalace contributors, used unmodified |
| `tzdata` | Apache-2.0 | IANA timezone database for Windows builds |
| `cryptography` | Apache-2.0 / BSD-3-Clause | Local keyring & AES-256-GCM / HKDF vault sealing |
| `pywebview` (Windows/macOS) | BSD-3-Clause | Optional embedded desktop window |
| `pystray` (Windows) | LGPL-3.0 | Optional system tray icon |
| `pillow` (Windows) | MIT-CMU | Tray icon rendering |
| `winrt-*` (Windows) | MIT | Windows StartupTask registration helper |

## Vendored Components & Local Patches

- **`tower/edge_widget/`** — Vendored companion widget built from
  `xeneon-edge-companion` (MIT; see [tower/edge_widget/LICENSE](tower/edge_widget/LICENSE)).
- **`tower/static/endpoint-marks.js`** — monochrome provider icons from
  `@lobehub/icons-static-svg` 1.107.0 (MIT, <https://github.com/lobehub/lobe-icons>).
  The marks are trademarks of their owners and are shown only to identify which
  service the Brain and Drone chips connect to; no endorsement is implied.

## Mind Format Specification

The Aedelgard Mind Format (`AEDMIND2`) is published separately under **CC BY 4.0**
at <https://github.com/avasol/aedelgard-mind-format>.
