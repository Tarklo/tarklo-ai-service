"""Prompts live as Markdown files next to this module, one per agent.

Each file may open with an HTML comment describing it (purpose, inputs, output); the loader
drops it. `{{include shared/house_style}}` pastes another prompt in. Single braces are ADK
state placeholders ({class_name} is filled from session state), so a prompt may only use
single braces for keys listed in its header's `state:` line; tests enforce this.
"""

import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).parent
_HEADER = re.compile(r"\A\s*<!--(.*?)-->\s*", re.S)
_INCLUDE = re.compile(r"\{\{include ([\w/]+)\}\}")
_STATE_KEY = re.compile(r"(?<!\{)\{([a-zA-Z_][\w:]*\??)\}(?!\})")


class PromptError(LookupError):
    pass


def _raw(name: str) -> str:
    path = ROOT / f"{name}.md"
    if not path.is_file():
        raise PromptError(f"prompt {name!r} not found at {path}")
    return path.read_text(encoding="utf-8")


def header(name: str) -> str:
    m = _HEADER.match(_raw(name))
    return m.group(1).strip() if m else ""


def declared_state(name: str) -> set[str]:
    """Keys named on the header's `state:` line, e.g. `state: class_name, roster`."""
    for line in header(name).splitlines():
        if line.strip().lower().startswith("state:"):
            return {k.strip() for k in line.split(":", 1)[1].split(",") if k.strip()}
    return set()


@lru_cache
def prompt(name: str) -> str:
    """The prompt text with its header removed and includes expanded."""
    text = _HEADER.sub("", _raw(name), count=1)
    return _INCLUDE.sub(lambda m: prompt(m.group(1)), text).strip() + "\n"


def state_keys(text: str) -> set[str]:
    return {k.rstrip("?") for k in _STATE_KEY.findall(text)}


def all_prompts() -> list[str]:
    return sorted(str(p.relative_to(ROOT).with_suffix("")) for p in ROOT.rglob("*.md"))
