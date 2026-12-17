"""Interaktive Zustände des Portals in echtem Chromium (HTMX, CSP, Dialoge, Fokus).

Die Datenbank wird vor dem Browserstart vorbereitet und erst nach dessen Ende geprüft, weil
die synchrone Playwright-API in einem Event-Loop läuft, in dem Django keine DB-Zugriffe erlaubt.
"""

from typing import Any

import pytest
from django.contrib.auth import get_user_model
from playwright.sync_api import expect, sync_playwright

from apps.domains.models import Domain, DomainMembership

pytestmark = pytest.mark.browser

HOST = "admin.example.net"


@pytest.fixture
def scenario(transactional_db: None) -> dict[str, Any]:
    user_model = get_user_model()
    admin = user_model.objects.create_user("admin", password="geheim-1234", is_superuser=True)
    helper = user_model.objects.create_user("helfer", password="geheim-1234")
    domain = Domain.objects.create(hostname="shop.example.de")
    return {"admin": admin, "helper": helper, "domain": domain}


def test_portal_interactions_in_a_real_browser(scenario: dict[str, Any], live_server: Any) -> None:
    domain = scenario["domain"]
    port = live_server.thread.port
    base = f"http://{HOST}:{port}"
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

        # Anmeldung ohne JavaScript-Besonderheiten
        page.goto(f"{base}/login/")
        page.get_by_label("Benutzername").fill("admin")
        page.get_by_label("Passwort").fill("geheim-1234")
        page.get_by_role("button", name="Anmelden").click()
        expect(page.get_by_role("link", name="shop.example.de")).to_be_visible()

        # Tabwechsel per HTMX: kein Neuladen der Seite, URL und aria-current folgen
        page.get_by_role("link", name="shop.example.de").click()
        page.wait_for_url(f"{base}/domains/{domain.uuid}/")
        page.evaluate("window.__marker = 'bleibt'")
        page.get_by_role("link", name="Mitglieder").click()
        page.wait_for_url(f"{base}/domains/{domain.uuid}/members/")
        expect(page.get_by_role("heading", name="Mitglieder", level=2)).to_be_visible()
        assert page.evaluate("window.__marker") == "bleibt"
        expect(page.get_by_role("link", name="Mitglieder")).to_have_attribute(
            "aria-current", "page"
        )

        # Zurück-Taste stellt den vorherigen Tab wieder her
        page.go_back()
        page.wait_for_url(f"{base}/domains/{domain.uuid}/")
        expect(page.get_by_role("heading", name="Revisionen")).to_be_visible()
        page.go_forward()
        expect(page.get_by_role("heading", name="Mitglieder", level=2)).to_be_visible()

        # Mitglied hinzufügen: Teilaktualisierung, Statusmeldung in der aria-live-Region
        page.get_by_label("Benutzer", exact=True).select_option(label="helfer")
        page.get_by_role("button", name="Hinzufügen").click()
        status = page.locator(".messages[aria-live=polite]")
        expect(status).to_contain_text("helfer wurde hinzugefügt")
        assert page.evaluate("window.__marker") == "bleibt"

        # Entfernen: Abbrechen im Bestätigungsdialog ändert nichts, Bestätigen entfernt
        dialogs: list[str] = []
        page.once("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        page.get_by_role("button", name="Entfernen").click()
        expect(page.get_by_role("rowheader", name="helfer")).to_be_visible()
        page.once("dialog", lambda d: (dialogs.append(d.message), d.accept()))
        page.get_by_role("button", name="Entfernen").click()
        expect(page.get_by_text("Noch keine Mitglieder")).to_be_visible()
        assert dialogs == ["helfer von dieser Domain entfernen?"] * 2

        # Tastaturbedienung: Tab erreicht den Link „Zum Inhalt springen“ zuerst und er ist sichtbar fokussiert
        page.goto(f"{base}/")
        page.keyboard.press("Tab")
        skip = page.get_by_role("link", name="Zum Inhalt springen")
        expect(skip).to_be_focused()
        assert skip.evaluate("el => getComputedStyle(el).outlineStyle") != "none"

        # Abmelden
        page.get_by_role("button", name="Abmelden").click()
        expect(page.get_by_role("heading", name="Anmelden")).to_be_visible()
        browser.close()

    assert violations == []  # die strikte CSP wurde nie verletzt
    assert not DomainMembership.objects.filter(domain=domain).exists()
