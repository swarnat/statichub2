"""Die Workflows erhalten Zugangsdaten und dürfen nur festgelegten fremden Code ausführen."""

import re
from pathlib import Path

WORKFLOWS = sorted((Path(__file__).resolve().parents[2] / ".github/workflows").glob("*.yml"))


def test_actions_are_pinned_to_a_commit() -> None:
    assert WORKFLOWS
    for workflow in WORKFLOWS:
        for line in re.findall(r"uses: (.+)", workflow.read_text()):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}  # v[\d.]+", line), (
                f"{workflow.name}: {line}"
            )


def test_checkout_keeps_no_token() -> None:
    for workflow in WORKFLOWS:
        text = workflow.read_text()
        assert text.count("actions/checkout@") == text.count("persist-credentials: false")
