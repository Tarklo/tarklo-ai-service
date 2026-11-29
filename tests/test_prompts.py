import re

import pytest

from app.prompts import PromptError, all_prompts, declared_state, prompt, state_keys

# Prompts the code loads by name.
USED = [
    "zuro/supervisor",
    "zuro/voice",
    "pilo/intake",
    "pilo/tutor",
    "pilo/guard",
    "pilo/escalation",
]


@pytest.mark.parametrize("name", USED)
def test_used_prompts_exist(name):
    assert prompt(name).strip()


def test_agent_prompts_exist():
    from app.agents.registry import AGENTS

    for name in AGENTS:
        assert prompt(f"agents/{name}").strip()


@pytest.mark.parametrize("name", all_prompts())
def test_only_declared_state_keys(name):
    """ADK fills {key} from session state; any other single-brace word would break the call."""
    used = state_keys(prompt(name))
    assert used <= declared_state(name) | _included_state(name), (
        f"{name} uses undeclared state keys {used - declared_state(name)}"
    )


@pytest.mark.parametrize("name", all_prompts())
def test_header_stripped_and_includes_resolved(name):
    text = prompt(name)
    assert not text.lstrip().startswith("<!--")
    assert "{{include" not in text


def test_missing_prompt():
    with pytest.raises(PromptError):
        prompt("nope/missing")


def _included_state(name: str) -> set[str]:
    from app.prompts import ROOT

    raw = (ROOT / f"{name}.md").read_text()
    keys: set[str] = set()
    for inc in re.findall(r"\{\{include ([\w/]+)\}\}", raw):
        keys |= declared_state(inc) | _included_state(inc)
    return keys
