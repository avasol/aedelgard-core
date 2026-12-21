# Security Policy

Aedelgard runs locally with access to your filesystem, shell, and API keys. Security boundaries are treated as core product invariants, not afterthoughts.

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues.

Instead, use **GitHub Private Vulnerability Reporting** under the repository's **Security -> Advisories -> Report a vulnerability** tab.

Please include:

- A clear description of the vulnerability and the affected component(s).
- Concrete reproduction steps or a minimal proof of concept.
- Your assessment of the impact (e.g., loopback bypass, keyring disclosure, sandbox escape, XSS, or prompt/tool boundary violation).

We aim to acknowledge reports within **3 business days** and coordinate a fix before public disclosure.

## Security Boundaries In Scope

We especially welcome reports affecting:

- **Loopback & approval isolation:** Tower binds to `127.0.0.1:8080` and restricts sensitive actions (including key management and approval settlement) to loopback or explicitly authenticated channels.
- **Local keyring & secret redaction:** Provider API keys stored in `local-keyring.enc` must never leak into logs, prompts, tool outputs, or exported repositories.
- **Worker drone sandboxing:** Sandboxed worker drones run without network access, without credentials or private memory mounted, and with read-only protected test files.
- **Extension signing:** `.aedext` packages require valid author signatures and review countersignatures before loading.
- **Web UI hardening:** XSS, CSRF, or unsafe URI handling in Tower or the Edge companion surface.

## Out of Scope / By Design

- **Exposing port `8080` publicly:** Tower has no built-in login and is designed for `127.0.0.1` only. Exposing it directly to a LAN or the public internet without an authenticated reverse proxy is unsupported.
- **Lost recovery keys:** Optional encrypted `AEDMIND2` backups sealed under a key made on the device (`aedkp_…`) cannot be opened by the service, which only ever receives a token derived from that key. A key the service issued (`aedk_…`) was seen by the service; make it private from the Aedelgard key page. Either way a lost key cannot be recovered.
- **User-approved destructive commands:** Commands explicitly approved by the operator through a red-tier or DEFCON 1 gate are operating as intended.

## Supported Versions

Security fixes are shipped continuously on the latest `main` / Mind release and the current Shell installer. Please update to the latest release before reporting an issue.
