# Architektur

| Bestandteil | Aufgabe |
|---|---|
| Caddy | HTTPS, statische Auslieferung, Reverse Proxy, JSON-Access-Logs |
| Django | Admin, Portal, Revisionen, Freigabe, Secrets, Funktionen |
| PostgreSQL | Domains, Rechte, Revisionen, verschlüsselte Secrets, Jobs, Audit |
| deploy-api und deployment-worker | Upload, Warteschlange und Verarbeitung |
| review-worker und browser | Review-Jobs und isolierte Screenshots |
| LogLynx | Auswertung der Caddy-Access-Logs |

Zielumgebung ist eine VM mit 2 vCPU und 8 GB RAM. Alle Dienste laufen ausschließlich als Docker-Container (Docker Compose), Daten liegen in Docker-Volumes. Die Websites selbst brauchen keine eigenen Container: Caddy liefert die Release-Dateien direkt aus. Siehe [Setup](setup.md).
