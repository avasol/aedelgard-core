"""The native app window must let the user save files.

WebView2 (pywebview) refuses downloads unless ALLOW_DOWNLOADS is set, so the
Lodge's "Get the widget", the extension export and "Download as plain text"
did nothing inside the app window. The setting must be on before
webview.start() runs, and an old pywebview without `settings` must not stop
the window from opening.
"""
import sys
import types
import urllib.request

import pytest

sys.path.insert(0, "packaging/common")


class _Events:
    def __init__(self):
        self.shown = self.loaded = self.closed = self

    def __iadd__(self, fn):
        return self


def _fake_webview(with_settings=True):
    mod = types.ModuleType("webview")
    seen = {}
    if with_settings:
        mod.settings = {"ALLOW_DOWNLOADS": False}

    def create_window(*a, **k):
        w = types.SimpleNamespace(events=_Events(), native=None)
        return w

    def start(**k):
        seen["settings_at_start"] = dict(getattr(mod, "settings", {}) or {})
        seen["started"] = True

    mod.create_window = create_window
    mod.start = start
    return mod, seen


@pytest.fixture
def launch(monkeypatch):
    import body_launch
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: None)
    monkeypatch.setattr(body_launch.time, "sleep", lambda s: None)
    return body_launch


def test_downloads_allowed_before_start(launch, monkeypatch):
    mod, seen = _fake_webview()
    monkeypatch.setitem(sys.modules, "webview", mod)
    launch.open_native_window("http://127.0.0.1:1/")
    assert seen.get("started")
    assert seen["settings_at_start"].get("ALLOW_DOWNLOADS") is True


def test_old_pywebview_without_settings_still_opens(launch, monkeypatch):
    mod, seen = _fake_webview(with_settings=False)
    monkeypatch.setitem(sys.modules, "webview", mod)
    launch.open_native_window("http://127.0.0.1:1/")
    assert seen.get("started")
