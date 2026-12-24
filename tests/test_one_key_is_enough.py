"""GitHub issue 2: with only an OpenAI key saved, Echo went on asking for an Anthropic one."""
import sys
from pathlib import Path

import pytest

BRIDGE = Path(__file__).resolve().parents[1] / "bridge"
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not (BRIDGE / "bridge.py").is_file(), reason="Echo's Windows bridge")
A, O, D, G = "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY"


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(BRIDGE))
    import bridge as b
    monkeypatch.setattr(b, "FREEFALL_CONFIG", tmp_path / "config.toml")
    b.ensure_config()
    return b


@pytest.mark.parametrize("keys, model", [([O], "luna"), ([D], "deepseek"), ([G, O], "luna"), ([A], "haiku"), ([A, O], "haiku"), ([G], "haiku"), ([], "haiku")])
def test_new_install_plans_with_the_key_it_has(bridge, keys, model):
    bridge.follow_keys(keys)
    assert bridge.current_model() == model
    need = bridge.PLANNER_KEYS[model][0]
    assert need in keys or not {A, O, D} & set(keys)  # nothing left to ask for


def test_a_choice_with_a_key_stays(bridge):
    bridge.set_model("luna")
    assert bridge.follow_keys([A, O]) is None and bridge.current_model() == "luna"


def test_a_planner_on_this_pc_stays(bridge):
    bridge.FREEFALL_CONFIG.write_text('provider = "local-planner:x"\n', encoding="utf-8")
    assert bridge.follow_keys([O]) is None and bridge.current_model() == "local"


def test_openai_alone_can_plan_and_decide(bridge, monkeypatch):
    for name in (A, "CLAUDE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(O, "test-value")
    bridge.follow_keys([O])
    from freefall.config import load_config
    from freefall.providers import get_provider
    cfg = load_config(path=bridge.FREEFALL_CONFIG)
    assert cfg.provider.startswith("openai:") and cfg.decider.startswith("openai:")
    assert get_provider(cfg.provider, cfg).name.startswith("openai:")
