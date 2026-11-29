"""EVENT IDENTITY — the body's autonomous routines announce WHAT they are
(2026-09-30). A deliberate restart and a routine morning must not arrive as the
same bare wall of text.
Run: python -m pytest tests/test_events.py -q
"""
from harness import events


def test_known_events_render_a_header():
    for key in ("morning", "wake", "heartbeat", "goodnight", "reflection"):
        h = events.header(key)
        assert h and "**" in h and "_" in h


def test_unknown_event_degrades_to_no_header():
    assert events.header("nope") == ""
    assert events.apply("nope", "body") == "body"
    assert events.title("nope") == ""


def test_apply_prepends_the_envelope():
    out = events.apply("morning", "Good morning.")
    assert out.endswith("Good morning.")
    assert out.startswith("\U0001F305")  # 🌅


def test_case_and_space_insensitive_lookup():
    assert events.is_event("  MORNING ")
    assert events.title("wake").startswith("\U0001F9DD")  # 🧝


def test_registry_is_the_single_source():
    # No channel that the body actually delivers on should be missing.
    assert events.is_event("wake")
    assert events.is_event("herald")
