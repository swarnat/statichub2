"""GitHub-PR und GitLab-MR mit festem Quellcommit. Keine direkten Zielbranch-Schreibzugriffe."""

import base64
import json
from collections.abc import Callable
from typing import Any

from .git import INVALID, GitError, GitReader, Inventory, _oid
from .models import Publication, SourceRepository

MAX_NUMBER = 2147483647
CONFLICT = "Git-Stand geändert. Keine Übernahme. Bitte erneut prüfen."
BLOCKED = "Merge noch nicht möglich. Prüfungen und Freigaben beim Anbieter kontrollieren."


class Publisher(GitReader):
    def __init__(self, repo: SourceRepository, job: Publication, guard: Callable[[], None]) -> None:
        super().__init__(repo)
        self.job = job
        self.guard = guard
        self.target = repo.branch
        self.source = f"statichub/edit-{job.turn}"
        self.title = f"StaticHub website update {job.turn}"
        self.requests = (
            self.base + "/pulls"
            if self.github
            else self.base.removesuffix("/repository") + "/merge_requests"
        )

    def write(self, path: str, data: dict[str, Any], method: str = "POST") -> Any:
        self.guard()
        return json.loads(self._request(method, path, body=json.dumps(data).encode()))

    def check_base(self) -> None:
        branch = self._json(f"/branches/{self.branch}")["commit"]
        if branch["sha" if self.github else "id"] != self.job.base:
            raise GitError(CONFLICT)

    def prepare(self, files: dict[str, bytes]) -> tuple[str, int]:
        inventory = self.inventory()
        if inventory.commit != self.job.base or self.source == self.target:
            raise GitError(CONFLICT)
        files = inventory.git_files(files)
        for path in files:
            parts = path.split("/")
            if (path in inventory.modes and path not in inventory.blobs) or any(
                inventory.modes.get("/".join(parts[:i]), "040000") != "040000"
                for i in range(1, len(parts))
            ):
                raise GitError(CONFLICT)
        if self.github:
            head = self.github_commit(inventory, files)
            data = {"title": self.title, "base": self.target, "head": self.source}
        else:
            head = self.gitlab_commit(inventory, files)
            data = {"title": self.title, "target_branch": self.target, "source_branch": self.source}
        result = self.write(self.requests, data)
        number = result["number" if self.github else "iid"]
        if type(number) is not int or not 0 < number <= MAX_NUMBER:
            raise GitError(INVALID)
        return head, number

    def github_commit(self, inventory: Inventory, files: dict[str, bytes]) -> str:
        tree = _oid(self._json(f"/git/commits/{inventory.commit}")["tree"]["sha"])
        entries = []
        for path, content in files.items():
            blob = self.write(
                self.base + "/git/blobs",
                {"encoding": "base64", "content": base64.b64encode(content).decode()},
            )
            entries.append(
                {
                    "path": self.path(path),
                    "type": "blob",
                    "mode": inventory.modes.get(path, "100644"),
                    "sha": _oid(blob["sha"]),
                }
            )
        result = self.write(self.base + "/git/trees", {"base_tree": tree, "tree": entries})
        commit = self.write(
            self.base + "/git/commits",
            {"message": self.title, "tree": _oid(result["sha"]), "parents": [inventory.commit]},
        )
        head = _oid(commit["sha"])
        self.write(self.base + "/git/refs", {"ref": "refs/heads/" + self.source, "sha": head})
        return head

    def path(self, name: str) -> str:
        return self.root + "/" + name if self.root else name

    def gitlab_commit(self, inventory: Inventory, files: dict[str, bytes]) -> str:
        actions = [
            {
                "action": "update" if path in inventory.blobs else "create",
                "file_path": self.path(path),
                "encoding": "base64",
                "content": base64.b64encode(content).decode(),
            }
            for path, content in files.items()
        ]
        result = self.write(
            self.base + "/commits",
            {
                "branch": self.source,
                "start_sha": inventory.commit,
                "commit_message": self.title,
                "actions": actions,
            },
        )
        if result["parent_ids"] != [inventory.commit]:
            raise GitError(CONFLICT)
        return _oid(result["id"])

    def merge(self) -> str:
        path = f"{self.requests}/{self.job.number}"
        info = json.loads(self._request("GET", path))
        if self.github:
            valid = (
                info["head"]["sha"] == self.job.head
                and info["head"]["ref"] == self.source
                and info["base"]["ref"] == self.target
            )
            merged = info["merged"] is True
            ready = (
                info["state"] == "open"
                and info["mergeable"] is True
                and info["mergeable_state"] == "clean"
            )
        else:
            valid = (
                info["sha"] == self.job.head
                and info["source_branch"] == self.source
                and info["target_branch"] == self.target
            )
            merged = info["state"] == "merged"
            ready = info["state"] == "opened" and info["detailed_merge_status"] == "mergeable"
        if not valid:
            raise GitError(CONFLICT)
        if merged:
            return _oid(info["merge_commit_sha"] or info.get("squash_commit_sha"))
        if not ready:
            raise GitError(BLOCKED)
        self.check_base()
        result = self.write(path + "/merge", {"sha": self.job.head}, "PUT")
        if self.github and result["merged"] is True:
            return _oid(result["sha"])
        if not self.github and result["state"] == "merged":
            return _oid(result["merge_commit_sha"] or result.get("squash_commit_sha"))
        raise GitError(BLOCKED)
