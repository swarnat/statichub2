"""GitHub-PR und GitLab-MR mit festem Quellcommit. Keine direkten Zielbranch-Schreibzugriffe."""

import base64
import json
import re
from collections.abc import Callable
from typing import Any

from .git import INVALID, OUTDATED, FinalError, GitError, GitReader, Inventory, OutdatedError, _oid
from .models import EditReview, Publication, SourceRepository

MAX_NUMBER = 2147483647
BLOCKED = "Die automatischen Prüfungen sind noch nicht erfolgreich abgeschlossen."
CLOSED = "Der Änderungsvorschlag wurde beim Git-Anbieter geschlossen."
MAX_SUMMARY = 1500


def comment(review: EditReview) -> str:
    """Nachweis der Prüfung im Portal für PR/MR und Merge-Commit.

    Die Zusammenfassung stammt von der KI. Als Zitat und ohne wirksame Steuerzeichen löst sie
    weder Erwähnungen, Ticketverweise, Kurzbefehle noch CI-Anweisungen aus.
    """
    summary = re.sub(r"[@#\[]", lambda m: m[0] + "\u200b", review.suggestion.summary.strip())
    quote = "\n".join("> " + line for line in summary[:MAX_SUMMARY].splitlines())
    lines = [
        "Im StaticHub-Portal geprüft und freigegeben.",
        "",
        quote,
        "",
        f"Browserprüfung: {review.pages} Seiten auf Desktop und Mobilgeräten ohne neue Fehler.",
    ]
    if review.shots.filter(unexpected=True).exists():
        lines.append("Änderungen außerhalb der Zielseite wurden bestätigt.")
    return "\n".join(lines)


class Publisher(GitReader):
    def __init__(self, repo: SourceRepository, job: Publication, guard: Callable[[], None]) -> None:
        super().__init__(repo)
        self.job = job
        self.guard = guard
        self.target = repo.branch
        self.source = job.branch
        self.title = f"StaticHub website update {job.turn}"
        self.comment = comment(job.review) if job.review else ""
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
            raise OutdatedError(OUTDATED)

    def prepare(self, files: dict[str, bytes]) -> tuple[str, int]:
        inventory = self.inventory()
        if inventory.commit != self.job.base or self.source == self.target:
            raise OutdatedError(OUTDATED)
        files = inventory.git_files(files)
        for path in files:
            parts = path.split("/")
            if (path in inventory.modes and path not in inventory.blobs) or any(
                inventory.modes.get("/".join(parts[:i]), "040000") != "040000"
                for i in range(1, len(parts))
            ):
                raise OutdatedError(OUTDATED)
        if self.github:
            head = self.github_commit(inventory, files)
            data = {
                "title": self.title,
                "body": self.comment,
                "base": self.target,
                "head": self.source,
            }
        else:
            head = self.gitlab_commit(inventory, files)
            data = {
                "title": self.title,
                "description": self.comment,
                "target_branch": self.target,
                "source_branch": self.source,
            }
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
            raise OutdatedError(OUTDATED)
        return _oid(result["id"])

    def merge_method(self) -> str:
        """Ein Repository kann Merge-Commits verbieten. Dann gilt die erste erlaubte Art."""
        settings = self._json("")
        for method, key in (("merge", "allow_merge_commit"), ("squash", "allow_squash_merge")):
            if settings.get(key) is not False:
                return method
        return "rebase"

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
            closed = info["state"] == "closed"
            ready = info["mergeable"] is True and info["mergeable_state"] == "clean"
        else:
            valid = (
                info["sha"] == self.job.head
                and info["source_branch"] == self.source
                and info["target_branch"] == self.target
            )
            merged = info["state"] == "merged"
            closed = info["state"] == "closed"
            ready = info["state"] == "opened" and info["detailed_merge_status"] == "mergeable"
        if not valid:
            raise OutdatedError(OUTDATED)
        if merged:
            return _oid(info["merge_commit_sha"] or info.get("squash_commit_sha"))
        if closed:
            raise FinalError(CLOSED)
        # Vor dem Warten auf Prüfungen, denn einen fremden Commit lösen sie nicht auf.
        self.check_base()
        if not ready:
            raise GitError(BLOCKED)
        data = {"sha": self.job.head}
        if self.github:
            data |= {"commit_message": self.comment, "merge_method": self.merge_method()}
        else:
            data["merge_commit_message"] = f"{self.title}\n\n{self.comment}"
        result = self.write(path + "/merge", data, "PUT")
        if self.github and result["merged"] is True:
            return _oid(result["sha"])
        if not self.github and result["state"] == "merged":
            return _oid(result["merge_commit_sha"] or result.get("squash_commit_sha"))
        raise GitError(BLOCKED)
