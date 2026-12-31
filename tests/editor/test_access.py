"""Rechteprüfung des Git-Tokens. Keine Anfrage darf etwas anlegen können."""

import json

import pytest

from apps.editor import access
from apps.editor.git import GitReader
from tests.editor.test_git import api, repo  # noqa: F401 - gemeinsame Fixtures

INVALID_REF = {"message": "statichub is not a valid ref name."}
TOKEN = {"scopes": ["api"]}
BRANCH = {"protected": True, "developers_can_merge": False}


def role(level: int | None) -> dict[str, object]:
    return {"permissions": {"project_access": level and {"access_level": level}}}


@pytest.mark.parametrize(
    ("statuses", "missing"),
    [
        ((422, 422), []),
        ((403, 422), ["Contents"]),
        ((422, 403), ["Pull requests"]),
        ((404, 404), ["Contents", "Pull requests"]),
    ],
)
def test_github(repo, api, statuses, missing):  # noqa: F811
    repo.provider = "github"
    for status in statuses:
        connection = api(INVALID_REF, status=status)
    allowed, note = access.check(GitReader(repo))
    assert allowed is not bool(missing)
    for label in ("Contents", "Pull requests"):
        assert (label in note) is (label in missing)
    calls = connection.request.call_args_list
    assert [c.args[1].rsplit("site", 1)[1] for c in calls] == ["/git/refs", "/pulls"]
    # Ohne „refs/heads/“ und ohne Branches lehnt GitHub beide Anfragen immer ab.
    bodies = [json.loads(c.kwargs["body"]) for c in calls]
    assert not bodies[0]["ref"].startswith("refs/")
    assert bodies[1] == {}


@pytest.mark.parametrize(
    ("status", "body"), [(500, {}), (403, {"message": "API rate limit exceeded"}), (201, {})]
)
def test_github_unclear(repo, api, status, body, caplog):  # noqa: F811
    repo.provider = "github"
    api(body, status=status)
    assert access.check(GitReader(repo)) == (None, access.UNKNOWN)
    assert f"HTTP {status}" in caplog.text


@pytest.mark.parametrize(
    ("token", "project", "branch", "missing"),
    [
        (TOKEN, role(40), BRANCH, ""),
        (TOKEN, role(30), {**BRANCH, "developers_can_merge": True}, ""),
        (TOKEN, role(30), {**BRANCH, "protected": False}, ""),
        (TOKEN, role(30), BRANCH, "Maintainer"),
        (TOKEN, role(20), BRANCH, "Developer"),
        ({"scopes": ["read_api"]}, role(40), BRANCH, "Scope api"),
    ],
)
def test_gitlab(repo, api, token, project, branch, missing):  # noqa: F811
    connection = api(token, project, branch)
    allowed, note = access.check(GitReader(repo))
    assert allowed is not bool(missing)
    assert missing in note
    assert {c.args[0] for c in connection.request.call_args_list} == {"GET"}


def test_gitlab_unclear(repo, api, caplog):  # noqa: F811
    api(TOKEN, role(None), BRANCH)
    assert access.check(GitReader(repo))[0] is None
    api([], role(40), BRANCH)
    assert access.check(GitReader(repo))[0] is None
    api({}, status=404)
    assert access.check(GitReader(repo))[0] is None
    assert "dummy-key" not in caplog.text
