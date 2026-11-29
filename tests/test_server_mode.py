"""SERVER MODE — one variable gives a source-run body its own house (2026-10-06).

The wound (twin evaluation, 2026-10-05): a body run straight from source on a
server set only some of its paths; everything else fell back to the user's
home (~/.mempalace/...). Its first boot wrote a daily-log stage and a scrub
backup into ANOTHER mind's folders on the same machine.

The installers already derive every path from one data dir
(body_launch.prepare_environment). The cure lifts that derivation into one
pure function, harness/data_layout.apply_data_root, used by BOTH doors:
the installer launcher and main.py when AEDELGARD_DATA_DIR is set.
"""
from pathlib import Path

from harness import data_layout

KEYS = {
    "AEDELGARD_CONFIG_DIR": "config",
    "AEDELGARD_MEMORY_DIR": "memory",
    "MEMPALACE_PATH": "palace",
    "MEMPALACE_PALACE_PATH": "palace",
    "PALACE_ARCHIVE_ROOT": "archive",
    "AEDELGARD_DEBUG_DIR": "debug",
    "AEDELGARD_DOTENV": ".env",
}


def test_apply_sets_every_path_under_the_data_dir(tmp_path):
    env: dict = {}
    root = data_layout.apply_data_root(tmp_path / "mind", env)
    assert root == (tmp_path / "mind").resolve()
    for key, sub in KEYS.items():
        assert env[key] == str(root / sub), key


def test_apply_creates_the_floors(tmp_path):
    root = data_layout.apply_data_root(tmp_path / "mind", {})
    for sub in ("config", "memory", "palace", "archive", "debug"):
        assert (root / sub).is_dir(), sub


def test_apply_never_overrides_an_explicit_choice(tmp_path):
    env = {"MEMPALACE_PATH": "/somewhere/else"}
    data_layout.apply_data_root(tmp_path / "mind", env)
    assert env["MEMPALACE_PATH"] == "/somewhere/else"


def test_no_path_points_at_home(tmp_path):
    env: dict = {}
    data_layout.apply_data_root(tmp_path / "mind", env)
    home = str(Path.home())
    for key in KEYS:
        assert not env[key].startswith(home + "/.mempalace"), key


def test_resolve_server_root(tmp_path, monkeypatch):
    assert data_layout.server_data_root({}) is None
    assert data_layout.server_data_root({"AEDELGARD_DATA_DIR": ""}) is None
    got = data_layout.server_data_root({"AEDELGARD_DATA_DIR": str(tmp_path)})
    assert got == tmp_path.resolve()
    monkeypatch.setenv("HOME", str(tmp_path))
    got = data_layout.server_data_root({"AEDELGARD_DATA_DIR": "~/m"})
    assert got == (tmp_path / "m").resolve()


def test_installer_door_derives_the_same_layout():
    """The signed installer launcher keeps its own copy until the next Shell
    cut (touching it routes a release to the three signed lanes). Until then
    this parity guard is the single truth: every path the launcher derives,
    apply_data_root derives identically."""
    import re
    path = Path(__file__).resolve().parent.parent / "packaging/common/body_launch.py"
    full = path.read_text(encoding="utf-8")
    start = full.index("def prepare_environment(")
    end = full.index("\ndef ", start + 1)
    src = full[start:end]
    launcher = dict(re.findall(
        r'os\.environ\.setdefault\("([A-Z_]+)",\s*str\(data_dir\s*/\s*"([^"]+)"\)\)', src))
    assert launcher, "launcher layout not found"
    assert launcher == KEYS


def test_main_applies_server_mode_before_loading_dotenv():
    src = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
    i_mode = src.find("server_data_root(")
    i_apply = src.find("apply_data_root(")
    i_dotenv = src.find("load_dotenv(")
    assert -1 < i_mode < i_dotenv, "server mode must be resolved before .env loads"
    assert -1 < i_apply < i_dotenv, "the layout must be applied before .env loads"
