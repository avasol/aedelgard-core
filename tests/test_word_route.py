"""Where the words go (harness/word_route.py): one plain line per endpoint."""
from harness import word_route as w


def test_this_machine_and_your_network_are_told_apart_from_a_company():
    assert w.where("http://localhost:11434/v1")["line"] == "stays on this machine"
    assert w.where("http://127.0.0.1:1234/v1")["reach"] == "local"
    assert w.where("http://[::1]:8000/v1")["reach"] == "local"
    lan = w.where("http://192.168.1.9:8000/v1")
    assert lan["reach"] == "network" and lan["line"] == "stays on your network (192.168.1.9)"
    assert w.where("http://gpu-box.local:8000/v1")["reach"] == "network"


def test_a_region_is_said_only_with_the_page_that_states_it():
    berget = w.where("https://api.berget.ai/v1")
    assert berget["line"] == "sent to Berget AI · in Europe" and berget["source"].startswith("https://")
    assert w.where("https://api.eu.mistral.ai/v1")["region"] == "EU"
    for url, who in [("https://api.anthropic.com", "Anthropic"), ("https://api.openai.com/v1", "OpenAI"),
                     ("https://api.mistral.ai/v1", "Mistral AI"), ("https://api.studio.nebius.ai/v1", "Nebius")]:
        r = w.where(url)
        assert r["reach"] == "remote" and r["line"] == "sent to " + who + " · region unknown" and r["source"] is None


def test_an_unknown_host_is_named_as_it_is_and_nothing_is_unknown_silently():
    assert w.where("https://openrouter.ai/api/v1")["line"] == "sent to openrouter.ai · region unknown"
    assert w.where("https://api.berget.ai.evil.example/v1")["to"] == "api.berget.ai.evil.example"
    for bad in ("", None, "not a url", "http://[bad"):
        assert w.where(bad)["line"] == "destination unknown"


def test_bedrock_says_the_aws_region_or_the_profile_geography():
    assert w.bedrock("eu-north-1", "amazon.nova-micro-v1:0")["line"] == "sent to Amazon Web Services · in AWS eu-north-1"
    assert w.bedrock("eu-north-1", "eu.amazon.nova-micro-v1:0")["region"] == "AWS regions in the EU"
    assert w.bedrock("us-east-1", "global.anthropic.claude-x")["region"] == "any AWS region worldwide"


def test_the_live_brain_is_read_from_the_provider_it_holds():
    class Client:
        base_url = "https://api.anthropic.com"

    class Anth:
        name = "anthropic"
        client = Client()

    class Local:
        name = "local"
        base_url = "http://localhost:11434/v1"

    class Rung:
        def __init__(self, p):
            self.p = p

        def get(self):
            return self.p

    class Ladder:
        name = "fallback"
        _rungs = [Rung(Anth()), Rung(Local())]
        _active = 1

    assert w.of_provider(Anth())["to"] == "Anthropic"
    assert w.of_provider(Ladder())["reach"] == "local"                     # the active rung, not the first
    assert w.of_provider(None)["line"] == "destination unknown"


def test_the_drone_state_says_where_its_words_go(tmp_path):
    import os
    from harness import drone_service, drone_setup
    entries = {"local": {"base_url": "http://127.0.0.1:11434/v1"}, "berget": {"key": "k"}}
    drone_service.configure(tmp_path, lambda slot: entries.get(slot))
    try:
        assert drone_service.state()["words"] is None                       # no drone, no line
        store = drone_setup.QualificationStore(os.path.join(str(tmp_path), "drone_state.json"))
        store.select("berget", "m")
        assert drone_service.state()["words"]["line"] == "sent to Berget AI · in Europe"
        store.select("local", "qwen3")
        assert drone_service.state()["words"]["line"] == "stays on this machine"
    finally:
        drone_service.configure(None, None)
