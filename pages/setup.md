# Setup

Für den Start brauchst du drei Dateien im selben Verzeichnis, `docker-compose.yml`, `seccomp_profile.json` und `.env`. Docker Compose lädt das fertige Image `swarnat/statichub:latest` von Docker Hub. Git, Quellcode und ein eigener Build entfallen.

Das Image enthält den Renderer für [optionale Templates](templates.md). Dafür muss der Linux-Kernel im Deployment-Worker und bei aktiviertem Editor auch im Editor-Worker einen zusätzlichen seccomp-Filter mit Thread-Synchronisierung zulassen. Prüfe das mit dem Beispiel auf einer Testdomain. Bei einer Sperre scheitert der Template-Auftrag, gewöhnliche Uploads brauchen den Renderer nicht.

Optional für [Datenquellen](datenquellen.md) in `.env` die erlaubten API-Hosts über `STATICHUB_HTTP_ALLOWED_HOSTS` eintragen, durch Kommas getrennt und ohne URL-Schema. Nach Änderungen die Docker-Dienste mit `docker compose up -d` aktualisieren. Der bestehende Deployment-Worker übernimmt die Zeitplanung.

## 1. Server und DNS vorbereiten

### Systemanforderungen

| Bereich | Was du brauchst |
|---|---|
| Server | Linux-VM mit 2 vCPU und 8 GB RAM |
| Speicher | Platz für alle Revisionen, auch für verworfene Entwürfe |
| Docker | [Docker Engine](https://docs.docker.com/engine/install/) ab Version 24 mit Compose-Plugin |
| Werkzeuge | `curl` und `openssl` |
| Netzwerk | TCP-Ports 80 und 443 für Caddy, auf dem Server frei und von außen erreichbar |

Prüfe nach der Installation mit `docker compose version`, ob das Compose-Plugin verfügbar ist.

### Hostnamen und DNS

Ersetze die Beispielzone `example.com` und die Serveradresse `203.0.113.10` durch deine Werte. Lege für die benötigten öffentlichen Namen jeweils einen A-Eintrag auf die Serveradresse an.

| Name in der Zone | Öffentlicher DNS-Eintrag | Standardadresse |
|---|---|---|
| `admin` | **Pflicht** | Portal unter `https://admin.example.com/` |
| `api` | **Pflicht für Uploads** | `https://api.example.com/api/v1/deployments/` |
| `*.preview` | **Ist optional** | Öffentliche Draft-Vorschau, z. B. `d-k7m4qx.preview.example.com` |

Die Startseite der API liefert erwartungsgemäß 404. Für die Basisdomain selbst und den internen Review brauchst du keinen DNS-Eintrag. Ergänze AAAA-Einträge nur bei funktionierender IPv6-Anbindung. Jede veröffentlichte Website erhält später einen eigenen DNS-Eintrag auf denselben Server. [Mehr zu DNS und TLS](caddy.md)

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

### Pflichtangaben für die Neuinstallation

| Variable | Beispielwert | Zweck |
|---|---|---|
| `STATICHUB_BASE_DOMAIN` | `example.com` | Domain oder Subdomain, aus der StaticHub die drei Hostnamen ableitet |
| `STATICHUB_ACME_EMAIL` | `admin@example.com` | Erreichbare Kontaktadresse für Zertifikate |

Trage die Basisdomain ohne `https://`, Port, Pfad oder abschließenden Punkt ein. Für die [Standardnamen aus Schritt 1](#hostnamen-und-dns) genügt diese eine Domainangabe.

### Pflichtangaben für Passwörter und Schlüssel

Ersetze jedes `change-me` durch einen eigenen Wert. Führe für jede der folgenden vier Variablen separat `openssl rand -hex 32` aus.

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

### Optionale Umgebungsvariablen

#### KI-Editor

**Ist optional** – Für [Editorprofile](editor.md) enthält `STATICHUB_EDITOR_ENDPOINTS` die exakten API-Basisadressen, durch Kommas getrennt, etwa `https://git.example.org/api/v4,https://model.example.org/v1`. Für Quellrepositorys sind GitHub.com und GitLab.com automatisch freigegeben. Trage nur die HTTPS-Basisadressen für Text- und Bilddienste sowie eigene Git-Server ein. Zugangsdaten gehören ausschließlich in die vorgesehenen Schlüsselfelder im Admin.

Aktiviere für die Bearbeitung das Compose-Profil `editor`. Aktualisiere auch den Browserdienst auf dieselbe Image-Version. Die Volumes `editor-ipc`, `hugo-ipc` und `render-ipc` enthalten die jeweiligen Unix-Sockets. Der Editor benötigt kein Release-Volume. Verwende für Updates ebenfalls das Profil `editor` und aktualisiere Worker, Hugo-Dienst und Runner gemeinsam, damit die Socket-Protokolle übereinstimmen.

```bash
docker compose --profile editor up -d editor-worker
docker compose --profile editor ps editor-worker editor-runner editor-hugo browser
```

Der Worker soll laufen, Runner, Hugo-Dienst und Browser sollen gesund sein. Bei einem Update die neue Compose-Datei mit dem Dienst `editor-hugo` übernehmen, die Django-Migrationen ausführen und alle Dienste auf dieselbe Image-Version bringen. Hugo ist bereits im Image enthalten. Prüfe anschließend mit einer Testdomain den [gesamten Ablauf](editor.md#bearbeitung-und-prufung).

Die folgenden Grenzen für [Editor-Medien](editor.md#medien-in-auftragsentwurfen) sind optional. Übernimm sie in die `.env` und erstelle nach Änderungen die betroffenen Container neu.

| Variable | Standard | Bedeutung |
|---|---|---|
| `STATICHUB_EDITOR_MEDIA_COUNT` | `20` | Website-Medien pro Entwurf, zusätzlich bis zu vier [Referenzbilder](editor.md#private-referenzbilder) |
| `STATICHUB_EDITOR_MEDIA_FILE_BYTES` | `20971520` | 20 MiB je Datei |
| `STATICHUB_EDITOR_MEDIA_TOTAL_BYTES` | `104857600` | 100 MiB insgesamt je Entwurf einschließlich Referenzbilder |

#### Eigene Hostnamen

**Ist optional** – Lass die drei Zeilen auskommentiert, wenn die automatisch gebildeten Namen passen. Entferne das `#` nur bei abweichenden Namen und passe den jeweiligen DNS-Eintrag an.

| Variable | Standard bei `example.com` | Eigener Wert |
|---|---|---|
| `STATICHUB_ADMIN_HOST` | `admin.example.com` | **Ist optional** |
| `STATICHUB_API_HOST` | `api.example.com` | **Ist optional** |
| `STATICHUB_PREVIEW_DOMAIN` | `preview.example.com` | **Ist optional** |

Trage die Vorschaudomain ohne Stern ein. Nur im DNS steht der Stern, etwa `*.preview.example.com`. Portal, API und Vorschau einschließlich der Draft-Subdomains sind reserviert. Bestehende Installationen mit expliziten Hostnamen funktionieren weiterhin.

#### Wildcard-Zertifikat für die Vorschau

**Ist optional** – Standardmäßig bezieht Caddy für jede Vorschauadresse bei Bedarf ein Zertifikat.

| Variable | Wert | Bedeutung |
|---|---|---|
| `STATICHUB_PREVIEW_TLS_MODE` | `on_demand` | Standard beibehalten oder für ein Wildcard-Zertifikat auf `dns` setzen |
| `STATICHUB_DNS_PROVIDER` | z. B. `hetzner` | Nur bei `dns` den Anbieter angeben |

Für `dns` vor dem ersten Start das Compose-Override und die separate Datei mit den DNS-Zugangsdaten [nach Anleitung einrichten](caddy.md#wildcard-uber-dns-01-aktivieren).

#### Mailversand

**Ist optional** – Lass die drei SMTP-Zeilen auskommentiert. Für [Formular-Mails](funktionen.md) kannst du pro Domain einen SMTP-Provider mit Anmeldung im Portal einrichten. Für einen gemeinsamen Standardserver ohne Anmeldung entfernst du das `#` und trägst die Werte deines Mailanbieters ein.

| Variable | Beispiel | Bedeutung |
|---|---|---|
| `STATICHUB_SMTP_HOST` | `smtp.example.com` | Vom Worker erreichbarer Mailserver des Anbieters |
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

Folge den Eingabeaufforderungen. Öffne anschließend deinen Admin-Host im Browser, hier `https://admin.example.com/`. Du solltest ein gültiges Zertifikat sehen und dich mit dem neuen Konto im [Portal](portal.md) anmelden können.

Für einen ersten Test lege eine Website mit passendem DNS-Eintrag im Direktmodus an. Rufe die Domain vor dem ersten Upload auf. Die [Baustellenseite](caddy.md#vor-der-ersten-veroffentlichung) sollte über HTTPS erscheinen. Erzeuge ein Deploy-Token und lade die [Beispielseite](https://github.com/swarnat/statichub2/raw/main/examples/plain-site.zip) wie unter [Deployment und Rollback](deployment.md) beschrieben hoch. Die API liefert HTTP 202. Rufe die Statusadresse bis `completed` ab und prüfe dann die Website. Für weitere Uploads kannst du eine [CI-Pipeline mit curl, Deploy-Image oder BusyBox-Shell einrichten](ci.md). Alle Varianten laufen auf dem CI-Runner. Auf dem StaticHub-Server wird dafür kein weiterer Container eingerichtet. Ersetze den dort verwendeten Beispielhost `api.example.com` durch deinen konfigurierten API-Host.

## Updates einspielen

Beim ersten Wechsel zum domainbezogenen Speicher ein Wartungsfenster einplanen. Uploads pausieren und die Jobs abschließen lassen. Vor dem Update Compose-Datei und Restore-Skript aktualisieren und die Datensicherung prüfen. Alte und neue Artefakte liegen zunächst parallel auf dem Volume. Plane zusätzlich Platz für die Daten jeder Domain und die größte entpackte Revision ein. Stoppe vor der Migration die bisherigen Worker und die API mit `docker compose down` nach dem Backup. Verzichte auf `-v`.

Der Django-Start übernimmt bestehende Revisionen per `scope_artifacts`. Er prüft alte Inhalte und Kopien, erstellt je Domain eigene Hardlinks und ersetzt jeden Revisionsverweis atomar. Bei Template-Revisionen prüft der Start auch [Originalarchiv, Eingabedaten und Ausgabe](betrieb.md). Plane Platz für eine Archivkopie und die entpackten Quellen ein. Bei Fehlern die Logs mit `docker compose logs django` prüfen, die Ursache beheben und den Start wiederholen. Bereits übernommene Artefakte bleiben erhalten. Die ursprünglichen globalen Webroots bleiben zur Sicherheit liegen. Nach der Migration `docker compose exec django python manage.py verify_restore` ausführen und die Live- und Draft-Seiten prüfen.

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
| `statichub-prod_releases` | Artefakte, Template-Originalarchive, Revisionen und Live-Zeiger aller Domains |
| `statichub-prod_reviews` | Screenshots und Review-Ergebnisse |
| `statichub-prod_render-ipc` | Unix-Socket für den Browser |
| `statichub-prod_static` | statische Dateien des Portals und Baustellenseite |
| `statichub-prod_caddy-config` | von StaticHub erzeugte Caddyfile |
| `statichub-prod_caddy-data` | Zertifikate und ACME-Konto von Caddy |
| `statichub-prod_accesslog` | Access-Log von Caddy |
| `statichub-prod_loglynx-data` | Statistik-Datenbank (nur mit Statistik) |

## Optional: Statistik

Die Zugriffsstatistik läuft als zusätzlicher Container mit dem Image `swarnat/loglynx:latest` (LogLynx mit Statusfilter). Ein anderes Image setzt optional `STATICHUB_LOGLYNX_IMAGE` in `.env`. Siehe [Statistik](statistik.md).

```bash
docker compose --profile statistik up -d
```
