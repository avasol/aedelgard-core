"""Suite-wide isolation: no test may touch the REAL body on the machine running it.

Found 2026-10-01: on Windows, test_heralds_and_dawn redirected only
XDG_DATA_HOME (a Linux variable), so body_launch.user_data_dir() resolved to the
real %APPDATA%\\Aedelgard and the test overwrote the live body's
autostart_state.json with its own simulated failure. BODY.md then reported
"heal could not run - No module named 'winrt'" for a Dawn that the OS shows
Enabled. Also: a test run from inside a live body inherits TOWER_DIR, so a test
Tower renders the LIVE Mind's templates instead of the repo's.
"""
import os

import pytest


@pytest.fixture(autouse=True)
def _isolate_from_the_live_body(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("userdata")
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.delenv("TOWER_DIR", raising=False)
    # Found 2026-10-14: a test run from INSIDE a live body inherits the body's
    # own AEDELGARD_DOTENV / AEDELGARD_CONFIG_DIR / AEDELGARD_DEBUG_DIR /
    # AEDELGARD_MEMORY_DIR / AGENT_MODEL ... so test_true_window's
    # POST /api/model claude-fable-5 rewrote the LIVE keyring and the body
    # woke next morning on a brain its keeper never chose. A test sees the
    # clean-env world the release gate sees: no inherited body, brain or keys.
    import os as _os
    for _name in list(_os.environ):
        if (_name.startswith(("AEDELGARD_", "AGENT_", "TOWER_"))
                or _name.endswith("_API_KEY")):
            monkeypatch.delenv(_name, raising=False)
    # Found 2026-10-15: the strip above missed the PALACE: a body exports
    # MEMPALACE_PATH / MEMPALACE_PALACE_PATH / PALACE_ARCHIVE_ROOT (see
    # harness.data_layout.LAYOUT), so the release gate's pytest held the LIVE
    # palace open and ran 21 min instead of ~4. Unset is not safe either: the
    # palace then falls back to ~/.mempalace, another real mind on a server.
    # So every palace path is PINNED into this test's own temp home.
    for _name in list(_os.environ):
        if _name.startswith(("MEMPALACE_", "PALACE_")):
            monkeypatch.delenv(_name, raising=False)
    _data = home / "aedelgard"
    monkeypatch.setenv("MEMPALACE_PATH", str(_data / "palace"))
    monkeypatch.setenv("MEMPALACE_PALACE_PATH", str(_data / "palace"))
    monkeypatch.setenv("PALACE_ARCHIVE_ROOT", str(_data / "archive"))
    # No test reaches the real Aedelsten for the provider list (SPEC_provider_slots):
    # offline means pinned slots only; tests that need a catalogue pass their own.
    try:
        from harness import provider_table

        def _offline():
            raise OSError("tests never reach Aedelsten")
        monkeypatch.setattr(provider_table, "_default_fetch", _offline)
    except ImportError:
        pass
    # No test stands on real ground (SPEC_ground): on an EC2 runner,
    # harness.ground would otherwise detect REAL AWS ground (IMDSv2 answers
    # here) and even probe Bedrock through the instance role — changing the
    # picker's rows under unrelated tests. Tests that want ground set
    # AEDELGARD_GROUND themselves.
    monkeypatch.setenv("AEDELGARD_GROUND", "none")
    # Nor does any test list models live from a provider or a cloud: the
    # background discovery never starts, and the snapshot starts empty.
    # Tests of harness.model_discovery call its probes directly.
    try:
        from harness import model_discovery
        monkeypatch.setattr(model_discovery, "run_probes", lambda creds: {})
        monkeypatch.setattr(model_discovery, "load_cache", lambda *a, **k: None)
        monkeypatch.setattr(model_discovery, "_state",
                            {"sources": {}, "fingerprint": None, "refreshed_at": 0.0})
    except ImportError:
        pass
    try:
        from harness import ground
        ground._reset()
    except ImportError:
        pass
    # Found 2026-10-24: harness.assignments is process-global. A test that built
    # a Tower around a MagicMock agent configured it at Path(<mock>).parent ==
    # ./MagicMock/mock.memory_dir/assignments IN THE REPO (MagicMock supports
    # __fspath__), and a later bell test then wrote a real job record into
    # that store, leaving the tree dirty; the release gate refused it.
    # Every test starts and ends with the projection unconfigured, and a
    # test that creates ./MagicMock fails by name instead of silently
    # dirtying the tree.
    import os as _os2
    _leak = _os2.path.join(_os2.getcwd(), "MagicMock")
    _leaked_before = _os2.path.exists(_leak)
    try:
        from harness import assignments as _assignments
        _assignments.configure(None)
    except ImportError:
        _assignments = None
    # A Tower built around a fake agent derives its data root from
    # Path(agent.memory.memory_dir).parent, which for a MagicMock is the
    # RELATIVE ./MagicMock/... (MagicMock supports __fspath__). The drone
    # service would build its assignment store there, inside the repo. Such a
    # root is redirected into this test's own temp home; a real path is
    # passed through untouched.
    try:
        from harness import drone_service as _drone_service
        _real_configure = _drone_service.configure

        def _contained_configure(data_root, *a, **k):
            if data_root is not None and "MagicMock" in os.fspath(data_root):
                data_root = str(home / "mock-data-root")
            return _real_configure(data_root, *a, **k)
        monkeypatch.setattr(_drone_service, "configure", _contained_configure)
    except ImportError:
        pass
    yield
    if _assignments is not None:
        _assignments.configure(None)
    if not _leaked_before and _os2.path.exists(_leak):
        import shutil as _shutil
        _shutil.rmtree(_leak, ignore_errors=True)
        pytest.fail("this test wrote ./MagicMock into the working tree: give "
                    "its fake agent a real memory_dir (tmp_path)", pytrace=False)


from pathlib import Path as _ConftestPath

_POOLED_BROWSER_CACHE: dict[_ConftestPath, bool] = {}


def _is_pooled_browser_file(path: _ConftestPath) -> bool:
    cached = _POOLED_BROWSER_CACHE.get(path)
    if cached is not None:
        return cached
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        _POOLED_BROWSER_CACHE[path] = False
        return False
    uses_pool = any(
        m in src for m in ("_browser_pool", "_tower_page", "_fidelity", "_palace")
    )
    conflicts = any(
        m in src for m in ("asyncio.run(", "run_until_complete(", "sync_playwright()")
    )
    res = uses_pool and not conflicts
    _POOLED_BROWSER_CACHE[path] = res
    return res


def pytest_runtest_setup(item):
    # sync_playwright().start() keeps an asyncio loop running on the main thread.
    # Shut the pool down before any test file that uses asyncio.run() or its own
    # sync_playwright() context, while keeping it warm across pooled browser tests.
    try:
        import _browser_pool
        if _browser_pool.is_active() and not _is_pooled_browser_file(_ConftestPath(item.path)):
            _browser_pool.shutdown()
    except Exception:
        pass
