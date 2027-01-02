from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
PUBLISH = yaml.safe_load((WORKFLOWS / "pip_publish.yml").read_text(encoding="utf-8"))


def test_a_release_is_published_only_by_a_tag_and_only_after_the_gate():
    # YAML 1.1 reads the key `on` as true.
    assert PUBLISH[True] == {"push": {"tags": ["v*.*.*"]}}
    assert PUBLISH["jobs"]["publish"]["needs"] == "checks"
    gate = PUBLISH["jobs"]["checks"]["steps"][0]["env"]["TEST_WORKFLOW"]
    assert (WORKFLOWS / gate).is_file()


def test_a_release_build_sees_the_tags_and_reuses_the_pushed_one():
    steps = PUBLISH["jobs"]["publish"]["steps"]

    def inputs(action: str) -> dict:
        return next(s["with"] for s in steps if s.get("uses", "").startswith(action))

    assert inputs("actions/checkout@")["fetch-depth"] == 0
    assert inputs("softprops/action-gh-release@")["tag_name"] == "${{ github.ref_name }}"
