"""Der Skill für KI-Harnesse darf nur nennen, was Doku, Portal und Code wirklich bieten."""

import json
import re
from pathlib import Path

import pytest
import yaml
from django.contrib.auth.models import User

from apps.domains.models import Domain
from apps.editor import folders
from apps.functions import routes
from apps.functions.models import FunctionEndpoint
from apps.releases import hugo, sources

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/statichub"
ENTRY = (SKILL / "SKILL.md").read_text(encoding="utf-8")
REFERENCES = set(re.findall(r"\((references/[a-z-]+\.md)\)", ENTRY))
TEXT = "\n".join([ENTRY, *((SKILL / path).read_text() for path in sorted(REFERENCES))])
PAGES = {path.stem for path in (ROOT / "pages").glob("*.md")}


def _blocks(text: str, language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```$", text, flags=re.MULTILINE | re.DOTALL)


def _block(needle: str, language: str = "yaml") -> str:
    (found,) = [block for block in _blocks(TEXT, language) if needle in block]
    return found


def test_frontmatter_names_the_folder_and_the_trigger() -> None:
    meta = yaml.safe_load(TEXT.split("---\n")[1])
    assert set(meta) == {"name", "description"}
    assert meta["name"] == "statichub"
    assert "Use when" in meta["description"]
    assert len(meta["description"]) <= 1024


def test_named_pages_and_example_files_exist() -> None:
    assert {str(path.relative_to(SKILL)) for path in SKILL.glob("references/*.md")} == REFERENCES
    assert not _blocks(ENTRY, "json")
    assert not _blocks(ENTRY, "yaml")
    named = set(re.findall(r"`([a-z-]+)` for ", ENTRY))
    assert named
    assert named <= PAGES
    for path in re.findall(r"`((?:examples|deploy)/[\w./-]+)`", TEXT):
        assert (ROOT / path).exists(), path


def test_workflow_matches_the_documented_one() -> None:
    documented = (ROOT / "pages/ci.md").read_text(encoding="utf-8")
    assert _block("actions/checkout") in _blocks(documented, "yaml")


def test_quoted_portal_labels_exist() -> None:
    portal = "".join(
        path.read_text(encoding="utf-8")
        for path in (ROOT / "apps/portal/templates").rglob("*.html")
    )
    labels = ("Deploy-Tokens", "Live schalten", "routes.yaml importieren")
    for label in (*labels, "Konfiguration übernehmen", "Quelle freigeben"):
        assert f"`{label}`" in TEXT
        assert label in portal


@pytest.mark.django_db
def test_contact_form_example_can_be_imported() -> None:
    admin = User.objects.create_superuser("skill-admin")
    domain = Domain.objects.create(hostname="www.example.org")
    result = routes.import_routes(admin, domain, _block("send_mail.v1"))
    assert result == {"profiles": 1, "endpoints": 1}
    endpoint = FunctionEndpoint.objects.get(domain=domain)
    form = _block("<form", "html")
    assert f'action="{endpoint.path}"' in form
    assert set(re.findall(r'name="(\w+)"', form)) == set(endpoint.config["fields"])


def test_upload_folder_example_is_valid_for_hugo() -> None:
    parsed = folders.parse(_block("folders:").encode(), "hugo")
    assert [item["title"] for item in parsed] == ["Bilder für Inhaltsseiten", "Dokumente"]


@pytest.mark.parametrize("reference", ["data-sources", "churchtools"])
def test_skill_source_examples(tmp_path: Path, reference: str) -> None:
    text = (SKILL / f"references/{reference}.md").read_text()
    *manifests, definition = _blocks(text, "json")
    for manifest in manifests:
        spec = json.loads(manifest)
        ((name, path),) = spec["sources"].items()
        target = tmp_path / path
        assert target.parent == tmp_path / ".statichub/sources"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(definition)
        template = "pages" in spec
        filename = "templates.json" if template else "hugo.json"
        (tmp_path / ".statichub" / filename).write_text(manifest)
        parse = sources.definitions if template else hugo.definitions
        assert parse(tmp_path) == {name: json.loads(definition)}
