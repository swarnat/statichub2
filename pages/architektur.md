# Architektur

Im Standard laufen API und Worker in eigenen Containern. In [Slim](setup.md) betreibt der Django-Container Gunicorn und den Deployment-Worker als getrennte Prozesse. Optional kommt dort der Mail-Worker hinzu. Endet ein Prozess, beendet das Startskript die übrigen und Docker startet die Gruppe neu. Browser und KI-Editor bleiben dem isolierten Standardbetrieb vorbehalten.

| Bestandteil | Aufgabe |
|---|---|
| Caddy | HTTPS, statische Auslieferung, Reverse Proxy, JSON-Access-Logs |
| Django | Admin, Portal, Revisionen, Freigabe, Secrets, Funktionen |
| PostgreSQL | Domains, Rechte, Revisionen, verschlüsselte Secrets, Jobs, Audit |
| deploy-api und deployment-worker | Upload, Warteschlange, optionale [Template-Verarbeitung](templates.md), [Datenaktualisierung](datenquellen.md) und Installation des statischen Webroots |
| review-worker und browser | Review-Jobs und isolierte Screenshots |
| editor-worker | Vermittelt Git, Inferenz, Medienprüfung, temporäres Template-Rendering und Browservergleich für den [KI-Editor](editor.md), ohne Zugriff auf Release-Volumes |
| editor-runner | Isolierter Python-Prozess pro Bearbeitung im optionalen Container ohne Netzwerk. Das einzige Volume enthält den Unix-Socket. |
| editor-hugo | Baut Hugo-Projekte seriell in temporären Verzeichnissen ohne Netzwerk, Zugangsdaten oder Release-Volumes. |
| hugo und hugo-worker | Optional: Der Worker übernimmt Uploads, Datenänderungen und den täglichen Neubau von [Hugo-Projekten](hugo.md). Gebaut wird im Dienst `hugo` ohne Netzwerk, Zugangsdaten oder Release-Volumes. |
| LogLynx | Auswertung der Caddy-Access-Logs von Master und [Auslieferungsknoten](knoten.md) |
| node-sync | Optional: gibt Live-Dateien und Zertifikate über das VPN an [Auslieferungsknoten](knoten.md) weiter. Liest Releases und Zertifikate nur lesend. |
| forms | Optional, nur auf einem Knoten: reicht Formulare an diesen Server weiter und [puffert sie bei dessen Ausfall](knoten.md#formulare-bei-einem-ausfall) verschlüsselt. |

Zielumgebung ist eine VM mit 2 vCPU und 8 GB RAM. Alle Dienste laufen ausschließlich als Docker-Container (Docker Compose), Daten liegen in Docker-Volumes. Die Websites selbst brauchen keine eigenen Container: Caddy liefert die Release-Dateien direkt aus. Siehe [Setup](setup.md).
