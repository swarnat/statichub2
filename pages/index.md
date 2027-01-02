# StaticHub – Admin-Dokumentation

StaticHub betreibt mehrere statische Websites auf einem gemeinsamen Server. Jedes Projekt veröffentlicht unabhängig aus seiner CI. Im Freigabemodus prüft ein Mensch jeden Upload. Reine Datenaktualisierungen können je Domain automatisch live gehen.

Diese Dokumentation richtet sich an Plattform-Admins.

## Einstieg

- **Neue Installation:** [Standard oder Slim mit drei Containern einrichten](setup.md)
- **Neue Website:** [CI einrichten](ci.md), auch mit dem [Skill für KI-Harnesse](ci.md#mit-einem-ki-harness-einrichten)
- **Entwicklung:** [Lokales Setup](lokales-setup.md)
- **Laufender Betrieb:** [Betrieb](betrieb.md), [Caddy, TLS und DNS](caddy.md)

## Funktionsumfang

| Bereich | Seite |
|---|---|
| Domains, Rechte, Portal | [Benutzerportal](portal.md) |
| KI-Editor, Playwright-Vergleich und Git-Übernahme | [KI-Editor konfigurieren](editor.md) |
| Deployments, Revisionen, Rollback | [Deployment und Rollback](deployment.md) |
| Gemeinsame Kopfzeilen und Seitendaten | [Templates beim Deployment](templates.md) |
| Externe Termine und automatische Aktualisierung | [Datenquellen](datenquellen.md) |
| Hugo-Projekte hochladen und täglich neu bauen | [Hugo-Projekte](hugo.md) |
| Termine und Beiträge aus ChurchTools | [ChurchTools](churchtools.md) |
| CI/CD mit curl, Deploy-Image oder BusyBox-Shell | [CI/CD-Integrationen](ci.md) |
| Freigabemodus und Draft-Vorschau | [Freigabemodus und Vorschau](freigabe.md) |
| Visueller Review | [Visueller Review](review.md) |
| Funktionsassistent, Konfiguration ohne Upload, SMTP-Provider und HTTP-Lesen | [Dynamische Funktionen](funktionen.md) |
| Zugriffsstatistik | [Statistik](statistik.md) |
| Websites über mehrere Server ausliefern | [Auslieferungsknoten](knoten.md) |
| Backup, Restore, Fehlersuche | [Betrieb](betrieb.md) |

## Lizenz

StaticHub ist Open Source und steht unter der [GNU General Public License Version 3](https://github.com/swarnat/statichub2/blob/main/LICENSE). Du darfst es nutzen, verändern und weitergeben. Mitgelieferte Software Dritter behält ihre eigene Lizenz.
