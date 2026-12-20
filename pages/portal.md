# Benutzerportal

Das Portal ist die Oberfläche für Benutzer und Admins und funktioniert auch ohne Zugang zum Django-Admin. Es läuft auf dem Admin-Host unter `/`. Die Oberfläche arbeitet mit HTMX: Teilbereiche werden ohne Seitenwechsel aktualisiert, alle Aktionen funktionieren aber auch ohne JavaScript.

## Anmeldung und Sichtbarkeit

Jeder Benutzer sieht nur Domains, an denen er Mitglied ist. Plattform-Admins (Superuser) sehen alle Domains. Fremde Domains liefern bewusst „nicht gefunden“, damit ihre Existenz nicht verraten wird.

## Rechte im Portal

| Bereich | Wer darf das |
|---|---|
| Domainliste und Revisionshistorie | jedes Mitglied der Domain |
| Revision live schalten (Rollback) | Mitglieder mit Recht „Release-Prüfung und Freigabe“ und Plattform-Admins |
| Domain anlegen, Einstellungen, Mitglieder, Deploy-Tokens | nur Plattform-Admins |

Alle Prüfungen laufen serverseitig am konkreten Objekt. Ein ausgeblendeter Knopf ist nie die einzige Sicherung.

## Vorschau öffnen

Bei einem aktiven Draft zeigt die Domainansicht die [Vorschau-Zugangsdaten](freigabe.md#zugriffsschutz-der-vorschau) für Mitglieder mit Freigaberecht und Plattform-Admins. Externe Prüfer erhalten dieselbe Adresse mit eigenem, befristetem Gastpasswort.

## Revisionen und Rollback

Die Revisionsliste zeigt pro Revision den Stand: **live**, **draft**, **früher live** oder **ersetzt**. „Live schalten“ aktiviert eine früher veröffentlichte Revision ohne Neubau, nach Rückfrage. Darunter steht der Verlauf der letzten Ereignisse (Upload, Rollback, Wiederherstellung) mit Urheber.

## Deploy-Tokens

Unter „Deploy-Tokens“ erzeugen Plattform-Admins Tokens, rotieren und widerrufen sie. Der Token-Wert erscheint nur einmal direkt nach dem Erzeugen oder Rotieren und wird danach nie wieder angezeigt (die Antwort wird nicht gecacht). Beim Rotieren wird das alte Token sofort ungültig.

## Mitglieder und Einstellungen

Admins ordnen Benutzer einer Domain zu und vergeben die drei Rechte Release-Prüfung/Freigabe, Statistik und Funktionskonfiguration. In den Einstellungen wird zwischen Direkt- und Freigabemodus umgestellt.

## Sicherheit

- Strikte Content-Security-Policy auf allen Portal-Seiten, ohne Inline-Skripte. HTMX wird als feste Version (2.0.11) mit dem Projekt ausgeliefert, nicht von einem CDN geladen.
- CSRF-Schutz auch für HTMX-Anfragen über den Header `X-CSRFToken`.
- Fragmente und Vollseiten werden über `Vary: HX-Request` getrennt, damit Caches sie nicht verwechseln.
- Statische Dateien (`/static/`) müssen in Produktion von Caddy ausgeliefert werden (siehe Betriebsanleitung, folgt in Etappe 5).
