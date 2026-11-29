import pytest

from scripts import export_graphs

EXPECTED = {
    "zuro": {"zuro", "list_classes", "create_assignment", "make_practice_set", "variants"},
    "practice": {"practice_planner", "practice_generator", "practice_verifier", "check_route"},
    "pilo": {"intake", "gather_context", "tutor", "guard", "check", "escalation", "finish"},
}


def test_dot_has_expected_nodes_and_edges(tmp_path):
    written = export_graphs.export(tmp_path)
    for name, expected in EXPECTED.items():
        dot = (tmp_path / f"{name}.dot").read_text()
        for node in expected:
            assert f"\t{node} [" in dot, f"{node} missing from {name}.dot"
    pilo = (tmp_path / "pilo.dot").read_text()
    assert "check -> tutor" in pilo and "check -> escalation" in pilo  # the leak retry loop
    assert tmp_path / "pilo.dot" in written


@pytest.mark.skipif(not export_graphs.has_dot(), reason="Graphviz `dot` binary not installed")
def test_images_render(tmp_path):
    export_graphs.export(tmp_path)
    for name in EXPECTED:
        assert (tmp_path / f"{name}.png").read_bytes()[:4] == b"\x89PNG"
        assert "<svg" in (tmp_path / f"{name}.svg").read_text()
