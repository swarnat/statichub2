# Setup

Für den Start brauchst du drei Dateien im selben Verzeichnis, `docker-compose.yml`, `seccomp_profile.json` und `.env`. Docker Compose lädt das fertige Image `swarnat/statichub:latest` von Docker Hub. Git, Quellcode und ein eigener Build entfallen.

## 1. Server und DNS vorbereiten

Plane eine Linux-VM mit 2 vCPU, 8 GB RAM und Platz für alle Revisionen ein. Installiere [Docker Engine](https://docs.docker.com/engine/install/) ab Version 24 mit dem Compose-Plugin sowie `curl` und `openssl`. Prüfe mit `docker compose version`, ob Compose verfügbar ist. Gib TCP-Port 80 und 443 für Caddy frei. Beide müssen von außen erreichbar und auf dem Server frei sein.

Angenommen, dir gehört `example.net` und dein Server hat die öffentliche IPv4-Adresse `203.0.113.10`. Ersetze beides durch deine eigenen Werte. Lege in der DNS-Zone `example.net` diese A-Einträge an. Ergänze AAAA-Einträge nur bei funktionierender IPv6-Anbindung.

| Name in der Zone | Ziel | Wofür? |
|---|---|---|
| `admin` | `203.0.113.10` | Portal für Benutzer und Administratoren |
| `api` | `203.0.113.10` | Uploads aus der CI |
| `*.preview` | `203.0.113.10` | Alle automatisch vergebenen Vorschauadressen |

Der interne Review läuft auf Loopback und benötigt keinen eigenen Hostnamen. Die späteren Websites erhalten jeweils ihren eigenen DNS-Eintrag auf denselben Server. [Mehr zu DNS und TLS](caddy.md)

## 2. Drei Dateien herunterladen

Führe die Befehle einmalig für eine **Neuinstallation** aus. Sie laden die Produktionskonfiguration aus `deploy/`. `docker-compose.yml` im Stammverzeichnis des Repositorys ist für die Entwicklung.

```bash
mkdir -m 700 statichub && cd statichub
umask 077
quelle=https://raw.githubusercontent.com/swarnat/statichub2/main/deploy
curl -fsSL "$quelle/compose.yaml" -o docker-compose.yml
curl -fsSL "$quelle/seccomp_profile.json" -o seccomp_profile.json
curl -fsSL "$quelle/env.example" -o .env
chmod 600 .env
```

Bleibe für alle weiteren Befehle in diesem Verzeichnis. Öffne `.env` in einem Texteditor.

## 3. Werte in .env eintragen

Standardmäßig bezieht Caddy für die einzelnen Vorschauadressen Zertifikate bei Bedarf. Optional lässt sich vor dem ersten Start [ein Wildcard-Zertifikat über DNS-01](caddy.md#wildcard-uber-dns-01-aktivieren) einrichten. Dafür kommen ein Compose-Override und eine separate Datei mit den Zugangsdaten des gewählten DNS-Anbieters hinzu. Ein eigenes Docker-Image ist nicht erforderlich.

### Welche Hostnamen gehören wohin?

Setze `STATICHUB_BASE_DOMAIN` auf deine Domain oder Subdomain. Aus `hub.example.net` entstehen automatisch `admin.hub.example.net`, `api.hub.example.net` und `preview.hub.example.net`. Die drei Einzelwerte sind optionale Überschreibungen. Bestehende Installationen mit expliziten Hostnamen funktionieren weiterhin. Lass `https://`, Port, Pfad und abschließenden Punkt weg.

| Variable | Beispielwert | Bedeutung |
|---|---|---|
| `STATICHUB_BASE_DOMAIN` | `example.net` | Basis für die folgenden drei Namen. Die Basis selbst benötigt keinen DNS-Eintrag. |
| `STATICHUB_ADMIN_HOST` | `admin.example.net` | Hier meldest du dich später unter `https://admin.example.net/` an. |
| `STATICHUB_API_HOST` | `api.example.net` | Die CI sendet Archive an `https://api.example.net/api/v1/deployments/`. Ein Aufruf der Startseite ergibt erwartungsgemäß 404. |
| `STATICHUB_PREVIEW_DOMAIN` | `preview.example.net` | Basis **ohne Stern**. StaticHub ergänzt den Namen des Drafts, etwa `d-k7m4qx.preview.example.net`. Nur im DNS steht `*.preview.example.net`. |
| `STATICHUB_ACME_EMAIL` | `admin@example.net` | Erreichbare E-Mail-Adresse für die Zertifikatsverwaltung. |

Portal, API und Vorschau einschließlich ihrer Draft-Subdomains sind reserviert. Deine eigentliche Website, etwa `www.example.org`, legst du später im Portal an.

### Passwörter und Schlüssel

Ersetze jedes `change-me` durch einen eigenen Wert. Führe für die ersten vier Zeilen jeweils neu `openssl rand -hex 32` aus.

| Variable | Zweck |
|---|---|
| `DJANGO_SECRET_KEY` | Django signiert damit Daten, etwa für Sitzungen. |
| `STATICHUB_INTERNAL_TOKEN` | Caddy weist sich damit bei internen Anfragen an Django aus. |
| `POSTGRES_PASSWORD` | Passwort des PostgreSQL-Administrators `postgres`. |
| `STATICHUB_DB_PASSWORD` | Passwort der eingeschränkten Rolle `statichub_app`. Verwende nur Hex-Zeichen, weil Compose es in die Datenbank-URL einsetzt. |

Erzeuge für `STATICHUB_SECRETS_KEY` einen Fernet-Schlüssel zur Verschlüsselung gespeicherter Secrets. Kopiere die ganze Ausgabe einschließlich des letzten `=` hinter `STATICHUB_SECRETS_KEY=`.

```bash
openssl rand -base64 32 | tr '+/' '-_'
```

!!! danger "Vor dem ersten Start sichern"
    Bewahre eine geschützte Kopie der `.env` getrennt vom [Datenbank-Backup](betrieb.md#backup-und-restore) auf. Ohne den ursprünglichen Fernet-Schlüssel kannst du gespeicherte Secrets nicht mehr lesen. PostgreSQL übernimmt die Passwörter nur beim ersten Start mit leerem Datenvolume.

### Optionaler Mailversand

Ohne Formular-Mails lässt du die drei SMTP-Zeilen auskommentiert. Für [Formular-Mails](funktionen.md) entfernst du das `#` und trägst die Werte deines Mailanbieters ein.

| Variable | Beispiel | Bedeutung |
|---|---|---|
| `STATICHUB_SMTP_HOST` | `smtp.example.net` | Vom Worker erreichbarer Mailserver des Anbieters |
| `STATICHUB_SMTP_PORT` | `587` | Port für den Mailversand |
| `STATICHUB_SMTP_STARTTLS` | `true` | Aktiviert die Verschlüsselung per STARTTLS |

## 4. Starten

```bash
docker compose up -d
docker compose ps
```

PostgreSQL legt Datenbank und Anwendungsrolle an. Django führt die Migrationen aus, sammelt statische Dateien und schreibt die Caddy-Konfiguration. Danach starten Caddy und die Worker. Alle neun regulären Dienste sollten laufen, `postgres` und `django` den Status `healthy` zeigen. Bei Problemen hilft die [Fehlersuche im Betrieb](betrieb.md).

## 5. Ersten Administrator anlegen und anmelden

```bash
docker compose exec django python manage.py createsuperuser
```

Folge den Eingabeaufforderungen. Öffne anschließend deinen Admin-Host im Browser, hier `https://admin.example.net/`. Du solltest ein gültiges Zertifikat sehen und dich mit dem neuen Konto im [Portal](portal.md) anmelden können.

Für einen ersten Test lege eine Website mit passendem DNS-Eintrag im Direktmodus an. Erzeuge ein Deploy-Token und lade die [Beispielseite](https://github.com/swarnat/statichub2/raw/main/examples/plain-site.zip) wie unter [Deployment und Rollback](deployment.md) beschrieben hoch. Die API liefert HTTP 202. Rufe die Statusadresse bis `completed` ab und prüfe dann die Website. Für alle weiteren Uploads kannst du eine [CI-Pipeline einrichten](ci.md). Ersetze den dort verwendeten Beispielhost `api.example.com` durch deinen konfigurierten API-Host.

## Updates einspielen

Beim ersten Wechsel zum domainbezogenen Speicher ein Wartungsfenster einplanen. Uploads pausieren und die Jobs abschließen lassen. Vor dem Update Compose-Datei und Restore-Skript aktualisieren und die Datensicherung prüfen. Alte und neue Artefakte liegen zunächst parallel auf dem Volume. Plane zusätzlich Platz für die Daten jeder Domain und die größte entpackte Revision ein. Stoppe vor der Migration die bisherigen Worker und die API mit `docker compose down` nach dem Backup. Verzichte auf `-v`.

Der Django-Start übernimmt bestehende Revisionen per `scope_artifacts`. Er prüft alte Inhalte und Kopien, erstellt je Domain eigene Hardlinks und ersetzt jeden Revisionsverweis atomar. Bei Fehlern die Logs mit `docker compose logs django` prüfen, die Ursache beheben und den Start wiederholen. Bereits übernommene Artefakte bleiben erhalten. Die ursprünglichen globalen Webroots bleiben zur Sicherheit liegen. Nach der Migration `docker compose exec django python manage.py verify_restore` ausführen und die Live- und Draft-Seiten prüfen.

Erstelle zuerst ein [Backup](betrieb.md#backup-und-restore). Behalte deine `.env` und führe im Installationsverzeichnis diese Befehle aus.

```bash
docker compose pull django
docker compose up -d
docker compose ps
```

Vor dem Update die Compose-Datei und das [Seccomp-Profil](https://github.com/swarnat/statichub2/blob/main/deploy/seccomp_profile.json) gemeinsam aktualisieren. Die CI muss ab jetzt den Auftragsstatus prüfen. Caddy nach der Migration neu starten, damit die neuen API-Routen greifen.

Django und die Worker verwenden dasselbe Image. Prüfe bei Änderungen an der Compose-Datei oder neuen Umgebungsvariablen auch die [aktuellen Vorlagen](https://github.com/swarnat/statichub2/tree/main/deploy).

## Daten und Volumes

Alle Daten liegen in benannten Docker-Volumes (Projektname `statichub-prod`). Ein `docker compose down` löscht sie nicht. **`docker compose down -v` löscht sie.**

| Volume | Inhalt |
|---|---|
| `statichub-prod_pgdata` | PostgreSQL-Daten |
| `statichub-prod_releases` | Artefakte, Revisionen und Live-Zeiger aller Domains |
| `statichub-prod_reviews` | Screenshots und Review-Ergebnisse |
| `statichub-prod_render-ipc` | Unix-Socket für den Browser |
| `statichub-prod_static` | statische Dateien des Portals |
| `statichub-prod_caddy-config` | von StaticHub erzeugte Caddyfile |
| `statichub-prod_caddy-data` | Zertifikate und ACME-Konto von Caddy |
| `statichub-prod_accesslog` | Access-Log von Caddy |
| `statichub-prod_loglynx-data` | Statistik-Datenbank (nur mit Statistik) |

## Optional: Statistik

Die Zugriffsstatistik läuft als zusätzlicher Container. Siehe [Statistik](statistik.md).

```bash
docker compose --profile statistik up -d
```
