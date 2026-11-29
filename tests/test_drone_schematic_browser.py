"""PROTECTED — job drone-schematic-1 (docs/SPEC_palace_convoy.md §13).

The website's architecture schematic, driven by real job states: every drone
job is a token standing at the station it has reached."""
from __future__ import annotations

from _tower_page import open_page

STATIONS = ["handed_off", "copy", "tests", "patch", "verdict"]
LABELS = ["Task handed off", "Throwaway copy", "Protected tests", "Patch for review", "Verdict"]


def _lane(job, state, last_tool=None, verdict=None, convoy=None, steps=3):
    return {"id": job * 12, "convoy": convoy, "state": state, "verdict": verdict, "steps": steps,
            "last_tool": last_tool}


TIDE = {"now": "2026-04-01T10:00:00+00:00", "at_work": 3, "stalled": 1, "groups": [
    {"convoy": "palace", "lanes": [_lane("a", "running", "read_file", convoy="palace"),
                                   _lane("b", "stalled", "run_tests", convoy="palace")]},
    {"convoy": None, "lanes": [_lane("c", "reviewing", "finish", verdict="pass"),
                               _lane("d", "done", "finish", verdict="fail"),
                               _lane("e", "running", None, steps=0)]}]}
EMPTY = {"at_work": 0, "stalled": 0, "groups": []}

JOBS = """[...document.querySelectorAll('#droneSchematic .ds-job')].map(e => ({
    job: e.dataset.job, at: e.closest('[data-stage]').dataset.stage, stalled: e.classList.contains('stalled'),
    verdict: e.dataset.verdict || '', convoy: e.dataset.convoy || ''}))"""


def _open(tide, fn):
    return open_page("drone_briefs.html", "/drone/briefs", fn, ctx={"briefs": []},
                     api={"/api/drone/tide": tide})


def test_five_stations_in_the_order_the_work_travels():
    def fn(page):
        page.wait_for_selector("#droneSchematic .ds-station")
        return (page.evaluate("[...document.querySelectorAll('#droneSchematic .ds-station')].map(e => e.dataset.stage)"),
                page.locator("#droneSchematic .ds-station .ds-label").all_inner_texts(),
                page.locator("#droneSchematic").get_attribute("aria-label"))
    (stages, labels, aria), _, calls = _open(TIDE, fn)
    assert stages == STATIONS and [l.strip() for l in labels] == LABELS and aria
    assert ("GET", "/api/drone/tide") in calls and all(m == "GET" for m, p in calls if p == "/api/drone/tide")


def test_each_job_stands_at_the_station_it_has_reached():
    def fn(page):
        page.wait_for_selector("#droneSchematic .ds-job")
        return {j["job"][0]: j for j in page.evaluate(JOBS)}
    jobs, _, _ = _open(TIDE, fn)
    assert {k: v["at"] for k, v in jobs.items()} == {
        "a": "copy", "b": "tests", "c": "patch", "d": "verdict", "e": "handed_off"}
    assert jobs["b"]["stalled"] and not jobs["a"]["stalled"]
    assert jobs["d"]["verdict"] == "fail" and jobs["c"]["verdict"] == "pass"
    assert jobs["a"]["convoy"] == "palace" and jobs["c"]["convoy"] == ""
    assert jobs["a"]["job"] == "a" * 12                                # the real job id, for the brief link


def test_stage_of_is_a_pure_reading_of_state_and_last_tool():
    def fn(page):
        page.wait_for_function("window.DroneSchematic && window.DroneSchematic.stageOf")
        return page.evaluate("""(() => { const s = window.DroneSchematic.stageOf; return [
            s({state: 'running', last_tool: null}), s({state: 'running', last_tool: 'list_dir'}),
            s({state: 'running', last_tool: 'grep'}), s({state: 'running', last_tool: 'write_file'}),
            s({state: 'running', last_tool: 'replace_in_file'}), s({state: 'stalled', last_tool: 'run_tests'}),
            s({state: 'running', last_tool: 'finish'}), s({state: 'finished', last_tool: 'run_tests'}),
            s({state: 'reviewing'}), s({state: 'done', verdict: 'pass'}), s({state: 'something-new'})]; })()""")
    got, _, _ = _open(EMPTY, fn)
    assert got == ["handed_off", "copy", "copy", "copy", "copy", "tests", "patch", "patch", "patch", "verdict",
                   "handed_off"]


def test_no_drones_says_so_and_refresh_asks_again():
    def fn(page):
        page.wait_for_function("window.DroneSchematic && document.querySelector('#droneSchematic .ds-empty')")
        text = page.locator("#droneSchematic .ds-empty").inner_text()
        page.evaluate("window.DroneSchematic.refresh()")
        page.wait_for_timeout(300)
        return text, page.locator("#droneSchematic .ds-job").count()
    (text, jobs), _, calls = _open(EMPTY, fn)
    assert "no drones at work" in text.lower() and jobs == 0
    assert calls.count(("GET", "/api/drone/tide")) >= 2


def test_the_schematic_is_its_own_file_and_stays_offline():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    js = (root / "tower/static/drone-schematic.js").read_text(encoding="utf-8")
    html = (root / "tower/templates/drone_briefs.html").read_text(encoding="utf-8")
    assert "/static/drone-schematic.js" in html and 'id="droneSchematic"' in html
    assert "http://" not in js and "https://" not in js
