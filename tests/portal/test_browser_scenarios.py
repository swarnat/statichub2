"""Interaktive Zustände des Portals in echtem Chromium (HTMX, CSP, Dialoge, Fokus).

Die Datenbank wird vor dem Browserstart vorbereitet und erst nach dessen Ende geprüft, weil
die synchrone Playwright-API in einem Event-Loop läuft, in dem Django keine DB-Zugriffe erlaubt.
"""

from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from playwright.sync_api import Dialog, Page, expect, sync_playwright

from apps.domains.models import Domain, DomainMembership
from apps.previews import access
from tests.editor.browser_coverage import portal_coverage
from tests.functions.conftest import deploy, mail_endpoint

pytestmark = pytest.mark.browser

HOST = "admin.example.net"


@pytest.fixture
def scenario(transactional_db: None) -> dict[str, Any]:
    user_model = get_user_model()
    admin = user_model.objects.create_user("admin", password="geheim-1234", is_superuser=True)
    helper = user_model.objects.create_user("helfer", password="geheim-1234")
    domain = Domain.objects.create(hostname="shop.example.de")
    return {"admin": admin, "helper": helper, "domain": domain}


def _login(page: Page, base: str) -> None:
    page.goto(f"{base}/login/")
    page.get_by_label("Benutzername").fill("admin")
    page.get_by_label("Passwort").fill("geheim-1234")
    page.get_by_role("button", name="Anmelden").click()
    expect(page.get_by_role("link", name="shop.example.de")).to_be_visible()


def _switch_tabs(page: Page, base: str, domain: Domain) -> None:
    """Tabwechsel per HTMX: kein Neuladen der Seite, URL, Historie und aria-current folgen."""
    page.get_by_role("link", name="shop.example.de").click()
    page.wait_for_url(f"{base}/domains/{domain.uuid}/")
    page.evaluate("window.__marker = 'bleibt'")
    page.get_by_role("link", name="Mitglieder").click()
    page.wait_for_url(f"{base}/domains/{domain.uuid}/members/")
    expect(page.get_by_role("heading", name="Mitglieder", level=1)).to_be_visible()
    assert page.evaluate("window.__marker") == "bleibt"
    expect(page.get_by_role("link", name="Mitglieder")).to_have_attribute("aria-current", "page")
    expect(page.get_by_role("link", name="Revisionen")).not_to_have_attribute(
        "aria-current", "page"
    )
    page.go_back()
    page.wait_for_url(f"{base}/domains/{domain.uuid}/")
    expect(page.get_by_role("heading", name="Revisionen", level=1)).to_be_visible()
    page.go_forward()
    expect(page.get_by_role("heading", name="Mitglieder", level=1)).to_be_visible()


def _restore_without_cache(page: Page, base: str, domain: Domain) -> None:
    """Zurück zu einem Bereich mit `hx-history=false` lädt die Seite samt Seitenleiste neu."""
    page.get_by_role("link", name="Funktionen").click()
    expect(page.get_by_role("heading", name="Funktionen", level=1)).to_be_visible()
    page.get_by_role("link", name="Mitglieder").click()
    expect(page.get_by_role("heading", name="Mitglieder", level=1)).to_be_visible()
    page.go_back()
    expect(page.get_by_role("heading", name="Funktionen", level=1)).to_be_visible()
    expect(page.get_by_role("link", name="Funktionen", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    page.get_by_role("link", name="Mitglieder").click()
    page.wait_for_url(f"{base}/domains/{domain.uuid}/members/")
    expect(page.get_by_role("heading", name="Mitglieder", level=1)).to_be_visible()


def _manage_members(page: Page) -> None:
    """Hinzufügen mit aria-live-Meldung, Entfernen mit Bestätigungsdialog (erst Abbruch, dann OK)."""
    page.get_by_label("Benutzer", exact=True).select_option(label="helfer")
    page.get_by_role("button", name="Hinzufügen").click()
    expect(page.locator(".messages[aria-live=polite]")).to_contain_text("helfer wurde hinzugefügt")
    assert page.evaluate("window.__marker") == "bleibt"

    dialogs: list[str] = []

    def answer(dialog: Dialog, *, accept: bool) -> None:
        dialogs.append(dialog.message)
        if accept:
            dialog.accept()
        else:
            dialog.dismiss()

    page.once("dialog", lambda d: answer(d, accept=False))
    page.get_by_role("button", name="Entfernen").click()
    expect(page.get_by_role("rowheader", name="helfer")).to_be_visible()
    page.once("dialog", lambda d: answer(d, accept=True))
    page.get_by_role("button", name="Entfernen").click()
    expect(page.get_by_text("Noch keine Mitglieder")).to_be_visible()
    assert dialogs == ["helfer von dieser Domain entfernen?"] * 2


def _keyboard_and_logout(page: Page, base: str) -> None:
    page.goto(f"{base}/")
    page.keyboard.press("Tab")
    skip = page.get_by_role("link", name="Zum Inhalt springen")
    expect(skip).to_be_focused()
    assert skip.evaluate("el => getComputedStyle(el).outlineStyle") != "none"
    page.get_by_role("button", name="Abmelden").click()
    expect(page.get_by_role("heading", name="Anmelden")).to_be_visible()


def test_portal_interactions_in_a_real_browser(scenario: dict[str, Any], live_server: Any) -> None:
    domain = scenario["domain"]
    base = f"http://{HOST}:{live_server.thread.port}"
    violations: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=[f"--host-resolver-rules=MAP {HOST} 127.0.0.1"])
        page = browser.new_page()
        page.on(
            "console",
            lambda msg: (
                violations.append(msg.text) if "Content Security Policy" in msg.text else None
            ),
        )
        _login(page, base)
        _switch_tabs(page, base, domain)
        _restore_without_cache(page, base, domain)
        _manage_members(page)
        _keyboard_and_logout(page, base)
        browser.close()

    assert violations == []  # die strikte CSP wurde nie verletzt
    assert not DomainMembership.objects.filter(domain=domain).exists()


@pytest.mark.parametrize("javascript", [True, False])
def test_preview_password(
    scenario: dict[str, Any], live_server: Any, settings: Any, tmp_path: Path, javascript: bool
) -> None:
    settings.RELEASE_ROOT = tmp_path / "releases"
    settings.MIN_FREE_BYTES = 0
    domain = scenario["domain"]
    Domain.objects.filter(pk=domain.pk).update(mode=Domain.Mode.APPROVAL)
    domain.refresh_from_db()
    deploy(domain)
    domain.refresh_from_db()
    password = access.credentials(domain).password
    base = f"http://{HOST}:{live_server.thread.port}"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=[f"--host-resolver-rules=MAP {HOST} 127.0.0.1"])
        page = browser.new_page(java_script_enabled=javascript)
        _login(page, base)
        page.get_by_role("link", name="shop.example.de").click()
        value = page.get_by_text(password, exact=True)
        if not javascript:
            expect(value).to_be_visible()
            expect(page.get_by_role("button", name="Anzeigen")).to_be_hidden()
            browser.close()
            return
        with portal_coverage(page, "secret", "secret.js"):
            page.reload()
            expect(value).to_be_hidden()
            page.get_by_role("button", name="Anzeigen").click()
            expect(value).to_be_visible()
            page.get_by_role("button", name="Verbergen").click()
            expect(value).to_be_hidden()
            # Ohne HTTPS gibt es keine Zwischenablage: Der Wert wird markiert statt kopiert.
            page.get_by_role("button", name="Kopieren").click()
            expect(value).to_be_visible()
            assert page.evaluate("getSelection().toString()") == password
            page.evaluate(
                "Object.defineProperty(navigator, 'clipboard', "
                "{value: {writeText: async (text) => { window.copied = text; }}})"
            )
            page.get_by_role("button", name="Kopieren").click()
            expect(page.get_by_role("button", name="Kopiert")).to_be_visible()
            assert page.evaluate("window.copied") == password
        browser.close()


@pytest.mark.parametrize("javascript", [True, False])
def test_configuration_without_upload(
    scenario: dict[str, Any], live_server: Any, settings: Any, tmp_path: Path, javascript: bool
) -> None:
    settings.RELEASE_ROOT = tmp_path / "releases"
    settings.MIN_FREE_BYTES = 0
    domain = scenario["domain"]
    mail_endpoint(scenario["admin"], domain)
    original = deploy(domain)
    base = f"http://{HOST}:{live_server.thread.port}"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=[f"--host-resolver-rules=MAP {HOST} 127.0.0.1"])
        page = browser.new_page(java_script_enabled=javascript)
        _login(page, base)
        page.goto(f"{base}/domains/{domain.uuid}/functions/")
        page.get_by_role("link", name="Bearbeiten", exact=True).click()
        page.get_by_label("Betreff").fill("Korrigiert")
        page.get_by_role("button", name="Endpunkt speichern").click()
        expect(page.get_by_text("Geändert · POST /api/contact")).to_be_visible()
        page.get_by_role("button", name="Konfiguration übernehmen").click()
        expect(page.locator(".messages")).to_contain_text("Revision 2 ist live")
        expect(page.get_by_role("button", name="Konfiguration übernehmen")).to_have_count(0)
        browser.close()
    domain.refresh_from_db()
    assert domain.live_revision.configured_from == original
    assert domain.live_revision.config_snapshot["endpoints"][0]["config"]["subject"] == "Korrigiert"
