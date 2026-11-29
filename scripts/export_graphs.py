"""Render the agent graphs to docs/graphs/<name>.{dot,svg,png}.

    make graphs        (or: uv run python -m scripts.export_graphs)

Graphs: zuro (supervisor and its tools), practice (practice-set workflow), pilo (tutor
workflow). The .dot source is always written; SVG and PNG need the Graphviz `dot` binary
(sudo apt install graphviz, or brew install graphviz).

Rendering only needs each graph's structure, so every role uses the offline fake model and
no API keys are required.
"""

import os
import shutil
import sys
from pathlib import Path

os.environ["TEXT_PROVIDER"] = "fake"
os.environ["TEXT_MODEL"] = "graph"
for _key in [k for k in os.environ if k.startswith("MODEL_")]:
    del os.environ[_key]

from google.adk.apps.app import App  # noqa: E402
from google.adk.cli.utils.graph_serialization import serialize_app_info  # noqa: E402
from google.adk.cli.utils.graph_visualization import plot_workflow_graph  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "docs" / "graphs"


def nodes() -> dict:
    from app.config import get_settings
    from app.graphs.pilo import pilo_workflow
    from app.graphs.practice import practice_workflow
    from app.graphs.zuro import zuro_agent

    get_settings.cache_clear()
    zuro_agent.cache_clear()
    return {"zuro": zuro_agent(), "practice": practice_workflow(), "pilo": pilo_workflow()}


def render(node, fmt: str) -> str | bytes:
    info = serialize_app_info(App(name=node.name, root_agent=node))
    return plot_workflow_graph(info, format=fmt, dark_mode=False)


def has_dot() -> bool:
    return shutil.which("dot") is not None


def export(out: Path = OUT) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    images = has_dot()
    for name, node in nodes().items():
        dot_path = out / f"{name}.dot"
        dot_path.write_text(render(node, "dot"), encoding="utf-8")
        written.append(dot_path)
        if images:
            (out / f"{name}.svg").write_text(render(node, "svg"), encoding="utf-8")
            (out / f"{name}.png").write_bytes(render(node, "png"))
            written += [out / f"{name}.svg", out / f"{name}.png"]
    return written


def main() -> int:
    for path in export():
        print(f"wrote {path.relative_to(OUT.parent.parent)}")
    if not has_dot():
        print(
            "Graphviz `dot` not found, so only .dot files were written. Install it for SVG/PNG:\n"
            "  sudo apt install graphviz   (or: brew install graphviz)\n"
            "then run `make graphs` again.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
