"""The pulse carries Jev's light trail beside its counted sources, so the
activity rail (signal-rail.js) hears a verdict given in any channel."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_the_pulse_carries_what_the_light_adjudicator_route_says():
    from tower.app import create_tower
    from tower import pulse_routes
    root = Path(tempfile.mkdtemp(prefix="ae-pulse-adj-"))
    (root / "config").mkdir()
    (root / "memory").mkdir()
    agent = MagicMock()
    agent.memory.config_dir, agent.memory.memory_dir = str(root / "config"), str(root / "memory")
    agent._running_turns = set()
    app = create_tower(agent=agent, scheduler=None)
    client = app.test_client()
    snap = client.get("/api/pulse").get_json()
    assert "adjudicator" not in (snap.get("_errors") or [])
    assert snap["adjudicator"] == client.get("/api/adjudicator?light=1").get_json()
    assert "calibration" not in snap["adjudicator"]                      # the light read
    assert "adjudicator" not in app.pulse.intervals                       # rides beside, like approvals
    assert pulse_routes.ADJUDICATOR_INTERVAL >= 30.0                      # it reads a file trail: slowly
