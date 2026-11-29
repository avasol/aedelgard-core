"""The dead drop's ledgers are per body: they never ride the mind zip (2026-10-02)."""
import io
import zipfile

from harness import mind_sync as ms


def test_drop_ledgers_and_identity_never_ride(tmp_path):
    kin = tmp_path / "config" / "kin"
    kin.mkdir(parents=True)
    for name in ("identity.key", "drop_seen.json", "drop_witness.jsonl", "peers.json"):
        (kin / name).write_text("x", encoding="utf-8")
    (tmp_path / "config" / "SOUL.md").write_text("soul", encoding="utf-8")
    with zipfile.ZipFile(io.BytesIO(ms.build_mind_zip(tmp_path))) as z:
        names = set(z.namelist())
    assert "config/kin/peers.json" in names and "config/SOUL.md" in names
    for private in ("identity.key", "drop_seen.json", "drop_witness.jsonl"):
        assert f"config/kin/{private}" not in names, private
