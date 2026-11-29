"""Article VII — THE WORKSHOP (sealed 2026-10-14).

Product doctrine for every mind that holds a worker drone. It rides the
prompt exactly when drone_dispatch is advertised, never otherwise, and it
carries principle only: no model names, prices, caps or paths.
"""
from harness import constitution, drone_service
from harness.memory import MemoryManager


def _mm(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    (cfg / "SOUL.md").write_text("# Soul\n\nI am.", encoding="utf-8")
    return MemoryManager(config_dir=str(cfg), memory_dir=str(tmp_path / "memory"))


_READY = {"selected": {"source": "x", "model": "m"}, "qualified": True,
          "sandbox": {"available": True}}


def test_workshop_is_a_pinned_article():
    assert "workshop" in constitution.ARTICLE_IDS
    art = next(a for a in constitution.ARTICLES if a["id"] == "workshop")
    assert art["text"] == constitution.WORKSHOP


def test_newborn_prompt_untouched_without_a_drone(tmp_path):
    drone_service.configure(None, None)
    text = _mm(tmp_path).build_stable_text()
    assert "The Workshop" not in text


def test_rides_beneath_the_toolbelt_when_drone_dispatchable(tmp_path, monkeypatch):
    monkeypatch.setattr(drone_service, "state", lambda: dict(_READY))
    text = _mm(tmp_path).build_stable_text()
    i_tool = text.index("# The Constitution — The Toolbelt")
    i_shop = text.index("# The Constitution — The Workshop")
    i_soul = text.index("# Soul")
    assert i_tool < i_shop < i_soul
    assert constitution.WORKSHOP in text


def test_absent_when_not_qualified_or_no_sandbox(tmp_path, monkeypatch):
    for broken in ({**_READY, "qualified": False},
                   {**_READY, "sandbox": {"available": False}},
                   {**_READY, "selected": None}):
        monkeypatch.setattr(drone_service, "state", lambda b=broken: dict(b))
        assert "The Workshop" not in _mm(tmp_path).build_stable_text()


def test_state_failure_never_breaks_the_prompt(tmp_path, monkeypatch):
    def boom():
        raise RuntimeError("disk gone")
    monkeypatch.setattr(drone_service, "state", boom)
    text = _mm(tmp_path).build_stable_text()
    assert "The Palace Protocol" in text and "The Workshop" not in text


def test_principle_only_no_mechanics():
    t = constitution.WORKSHOP
    for rot in ("DeepSeek", "Nebius", "Kimi", "Berget", "$", "bin/drone",
                "max_steps", "Galadriel"):
        assert rot not in t, rot
    for core in ("tests first", "let go", "clean checkout", "never edit a test",
                 "inspect your spec first"):
        assert core.lower() in t.lower(), core
