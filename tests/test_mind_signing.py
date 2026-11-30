"""Acceptance tests for Ed25519-signed Route A Mind bundles (harness/mind_verify.py).

Covers:
  - Direct root-key signing & verification
  - Two-tier offline-root -> delegated operational release key signing & verification
  - Fail-closed rejection of unsigned, tampered, unknown-key, expired, and revoked manifests
  - Monotonic version anti-downgrade guard (1.28.158-mind -> 1.28.157-mind refused)
  - HTTPS host allowlist enforcement
  - Byte-exact ZIP size + SHA-256 verification
  - Zip-slip path traversal and symlink rejection before any file write
  - Optional AEDELGARD_MIND_TRUST_PUBKEY self-builder override
"""
from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from harness import mind_verify as mv


def _make_zip(members: dict[str, bytes], symlinks: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    nul_replacements: list[tuple[bytes, bytes]] = []
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            if "\x00" in name:
                # CPython's ZipInfo.__init__ truncates at NUL on write, so write
                # a same-length placeholder and patch the raw header bytes after.
                placeholder = name.replace("\x00", "X")
                zf.writestr(placeholder, data)
                nul_replacements.append((placeholder.encode("utf-8"), name.encode("utf-8")))
            else:
                zf.writestr(name, data)
        for link_name, target in (symlinks or {}).items():
            info = zipfile.ZipInfo(link_name)
            info.create_system = 3  # Unix
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, target)
    raw = buf.getvalue()
    for placeholder_b, real_b in nul_replacements:
        raw = raw.replace(placeholder_b, real_b)
    return raw


def _base_manifest(zip_data: bytes, *, version: str = "1.28.159-mind",
                   url: str | None = None,
                   published_at: str = "2026-12-01T10:00:00Z") -> dict:
    return {
        "format": 1,
        "version": version,
        "url": url if url is not None else f"https://aedelgard-minds.s3.eu-north-1.amazonaws.com/mind-{version}.zip",
        "sha256": hashlib.sha256(zip_data).hexdigest(),
        "size": len(zip_data),
        "min_shell": "0.28.3",
        "published_at": published_at,
        "source_commit": "a" * 40,
    }


class TestDirectRootSigning:
    def test_valid_root_signed_manifest_and_zip(self):
        root = mv.generate_key()
        roots = {"mind-root-1": root["public"]}
        zdata = _make_zip({"harness/hello.py": b"x = 1\n", "main.py": b"pass\n"})
        manifest = mv.sign_manifest(_base_manifest(zdata), root, key_id="mind-root-1")

        res = mv.verify_manifest_and_zip(
            manifest, zdata, local_version="1.28.158-mind", root_keys=roots,
        )
        assert res["verified"] is True
        assert res["version"] == "1.28.159-mind"
        assert res["key_id"] == "mind-root-1"
        assert res["delegated"] is False
        assert res["fingerprint"] == mv.fingerprint(root["public"])

    def test_missing_signing_block_is_refused(self):
        root = mv.generate_key()
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = _base_manifest(zdata)

        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest(manifest, root_keys={"mind-root-1": root["public"]})

    def test_tampered_sha256_fails_signature(self):
        root = mv.generate_key()
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(_base_manifest(zdata), root, key_id="mind-root-1")
        manifest["sha256"] = "0" * 64

        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest(manifest, root_keys={"mind-root-1": root["public"]})

    def test_tampered_version_fails_signature(self):
        root = mv.generate_key()
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(_base_manifest(zdata), root, key_id="mind-root-1")
        manifest["version"] = "9.9.9-mind"

        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest(manifest, root_keys={"mind-root-1": root["public"]})

    def test_tampered_zip_byte_fails_integrity(self):
        root = mv.generate_key()
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(_base_manifest(zdata), root, key_id="mind-root-1")
        tampered = zdata[:-1] + bytes([zdata[-1] ^ 0xFF])

        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest_and_zip(
                manifest, tampered, root_keys={"mind-root-1": root["public"]},
            )

    def test_unknown_key_is_refused(self):
        attacker = mv.generate_key()
        real_root = mv.generate_key()
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(_base_manifest(zdata), attacker, key_id="mind-root-1")

        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest(manifest, root_keys={"mind-root-1": real_root["public"]})


class TestDelegatedSigning:
    def test_valid_delegated_manifest_verifies(self):
        root = mv.generate_key()
        ops = mv.generate_key()
        roots = {"mind-root-1": root["public"]}
        delegation = mv.sign_delegation(
            root,
            root_id="mind-root-1",
            key_id="mind-rel-2026-q4",
            public_key=ops["public"],
            not_before="2026-11-01T00:00:00Z",
            not_after="2027-03-01T00:00:00Z",
        )
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(
            _base_manifest(zdata, published_at="2026-12-01T10:00:00Z"),
            ops,
            key_id="mind-rel-2026-q4",
            delegation=delegation,
        )

        res = mv.verify_manifest(manifest, root_keys=roots)
        assert res["verified"] is True
        assert res["delegated"] is True
        assert res["key_id"] == "mind-rel-2026-q4"
        assert res["fingerprint"] == mv.fingerprint(ops["public"])

    def test_expired_delegation_is_refused(self):
        root = mv.generate_key()
        ops = mv.generate_key()
        delegation = mv.sign_delegation(
            root,
            root_id="mind-root-1",
            key_id="mind-rel-2026-q3",
            public_key=ops["public"],
            not_before="2026-07-01T00:00:00Z",
            not_after="2026-10-01T00:00:00Z",
        )
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(
            _base_manifest(zdata, published_at="2026-12-01T10:00:00Z"),
            ops,
            key_id="mind-rel-2026-q3",
            delegation=delegation,
        )

        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest(manifest, root_keys={"mind-root-1": root["public"]})

    def test_revoked_delegated_key_is_refused(self):
        root = mv.generate_key()
        ops = mv.generate_key()
        delegation = mv.sign_delegation(
            root,
            root_id="mind-root-1",
            key_id="mind-rel-compromised",
            public_key=ops["public"],
            not_before="2026-11-01T00:00:00Z",
            not_after="2027-03-01T00:00:00Z",
        )
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(
            _base_manifest(zdata),
            ops,
            key_id="mind-rel-compromised",
            delegation=delegation,
        )

        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest(
                manifest,
                root_keys={"mind-root-1": root["public"]},
                revoked_key_ids={"mind-rel-compromised"},
            )

    def test_forged_delegation_from_untrusted_root_is_refused(self):
        real_root = mv.generate_key()
        fake_root = mv.generate_key()
        ops = mv.generate_key()
        delegation = mv.sign_delegation(
            fake_root,
            root_id="mind-root-1",
            key_id="mind-rel-2026-q4",
            public_key=ops["public"],
            not_before="2026-11-01T00:00:00Z",
            not_after="2027-03-01T00:00:00Z",
        )
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(
            _base_manifest(zdata), ops, key_id="mind-rel-2026-q4", delegation=delegation,
        )

        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest(manifest, root_keys={"mind-root-1": real_root["public"]})


class TestAntiDowngradeAndTransport:
    def test_downgrade_is_refused(self):
        root = mv.generate_key()
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(
            _base_manifest(zdata, version="1.28.157-mind"), root, key_id="mind-root-1",
        )
        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest(
                manifest, local_version="1.28.158-mind",
                root_keys={"mind-root-1": root["public"]},
            )

    def test_same_version_is_refused_as_non_advancing(self):
        root = mv.generate_key()
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(
            _base_manifest(zdata, version="1.28.158-mind"), root, key_id="mind-root-1",
        )
        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest(
                manifest, local_version="1.28.158-mind",
                root_keys={"mind-root-1": root["public"]},
            )

    def test_numeric_version_ordering_handles_multi_digit_components(self):
        assert mv.version_key("1.28.100-mind") > mv.version_key("1.28.99-mind")
        assert mv.version_key("1.28.10-mind") > mv.version_key("1.28.9-mind")

    @pytest.mark.parametrize("bad_url", [
        "http://aedelgard-minds.s3.eu-north-1.amazonaws.com/mind-1.28.159-mind.zip",
        "https://evil.example.com/mind-1.28.159-mind.zip",
        "file:///tmp/mind.zip",
        "",
    ])
    def test_untrusted_or_non_https_url_is_refused(self, bad_url):
        root = mv.generate_key()
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(
            _base_manifest(zdata, url=bad_url), root, key_id="mind-root-1",
        )
        with pytest.raises(mv.MindSigningError):
            mv.verify_manifest(manifest, root_keys={"mind-root-1": root["public"]})

    def test_url_mirror_change_does_not_invalidate_signature(self):
        """URL is intentionally outside signed payload so CDN/mirror moves work."""
        root = mv.generate_key()
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(_base_manifest(zdata), root, key_id="mind-root-1")
        manifest["url"] = "https://downloads.aedelgard.com/mind-1.28.159-mind.zip"

        res = mv.verify_manifest(manifest, root_keys={"mind-root-1": root["public"]})
        assert res["verified"] is True

    def test_env_trust_pubkey_override_for_self_builders(self):
        fork_key = mv.generate_key()
        zdata = _make_zip({"main.py": b"pass\n"})
        manifest = mv.sign_manifest(_base_manifest(zdata), fork_key, key_id="env-override")

        res = mv.verify_manifest(
            manifest,
            root_keys=None,
            env={"AEDELGARD_MIND_TRUST_PUBKEY": fork_key["public"]},
        )
        assert res["verified"] is True


class TestSafeZipExtraction:
    def test_clean_zip_extracts_all_members(self, tmp_path: Path):
        zdata = _make_zip({
            "harness/a.py": b"a = 1\n",
            "tower/b.html": b"<h1>ok</h1>",
        })
        dest = tmp_path / "stage"
        extracted = mv.safe_extract_zip(zdata, dest)
        assert set(extracted) == {"harness/a.py", "tower/b.html"}
        assert (dest / "harness" / "a.py").read_bytes() == b"a = 1\n"

    @pytest.mark.parametrize("evil_name", [
        "../escape.py",
        "harness/../../escape.py",
        "/etc/passwd",
        "good.py\x00evil.py",
    ])
    def test_zip_slip_traversal_refused_before_any_write(self, tmp_path: Path, evil_name: str):
        zdata = _make_zip({"legit.py": b"ok = True\n", evil_name: b"pwned\n"})
        dest = tmp_path / "stage"
        with pytest.raises(mv.MindSigningError):
            mv.safe_extract_zip(zdata, dest)
        assert not (dest / "legit.py").exists()
        assert not (tmp_path / "escape.py").exists()

    def test_symlink_member_refused_before_any_write(self, tmp_path: Path):
        zdata = _make_zip({"legit.py": b"ok = True\n"}, symlinks={"link.py": "/etc/passwd"})
        dest = tmp_path / "stage"
        with pytest.raises(mv.MindSigningError):
            mv.safe_extract_zip(zdata, dest)
        assert not (dest / "legit.py").exists()
