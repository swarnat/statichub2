# Setup

Wähle die Variante vor dem Download. Docker Compose lädt beide Tags aus demselben Docker-Hub-Repository `swarnat/statichub`. Git und ein eigener Build entfallen.

| Variante | Compose-Vorlage | Tag | Container mit den empfohlenen Einstellungen |
|---|---|---|---|
| Standard | `compose.yaml` | `latest` | 9 mit separater Upload-API, Workern und isoliertem Browser |
| Slim | `compose.slim.yaml` | `slim` | 3 für PostgreSQL, Caddy und Django einschließlich Upload-API und Hintergrundarbeit |

Beide unterstützen Deployment, Baustellenseite, Revisionen, Vorschau, manuelle Freigabe und Rollback. Slim spart Platz und teilt die Ressourcen des Django-Containers zwischen Portal, Uploads und Worker. Für visuelle Reviews oder den KI-Editor wähle Standard.

Beide Tags enthalten den Renderer für [Templates](templates.md). Dafür muss der Linux-Kernel im Deployment-Worker und bei aktiviertem Editor auch im Editor-Worker einen zusätzlichen seccomp-Filter mit Thread-Synchronisierung zulassen. Prüfe das mit dem Beispiel auf einer Testdomain. Bei einer Sperre scheitert der Template-Auftrag, gewöhnliche Uploads brauchen den Renderer nicht.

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
| `*.preview` | **Ist optional** | Vorschau von Draft und Live-Stand mit Passwort, z. B. `d-k7m4qx.preview.example.com` und `l-k7m4qx.preview.example.com` |

Die Startseite der API liefert erwartungsgemäß 404. Für die Basisdomain selbst und den internen Review brauchst du keinen DNS-Eintrag. Ergänze AAAA-Einträge nur bei funktionierender IPv6-Anbindung. Jede veröffentlichte Website erhält später einen eigenen DNS-Eintrag auf denselben Server. [Mehr zu DNS und TLS](caddy.md)

## 2. Dateien herunterladen

Führe die Befehle einmalig für eine **Neuinstallation** aus. Sie laden die Produktionskonfiguration aus `deploy/`. `docker-compose.yml` im Stammverzeichnis des Repositorys ist für die Entwicklung.

```bash
mkdir -m 700 statichub && cd statichub
umask 077
quelle=https://raw.githubusercontent.com/swarnat/statichub2/main/deploy
# Für Slim hier variante=slim setzen
variante=standard
if [ "$variante" = slim ]; then
  curl -fsSL "$quelle/compose.slim.yaml" -o docker-compose.yml
else
  curl -fsSL "$quelle/compose.yaml" -o docker-compose.yml
  curl -fsSL "$quelle/seccomp_profile.json" -o seccomp_profile.json
fi
curl -fsSL "$quelle/env.example" -o .env
chmod 600 .env
```

Bleibe für alle weiteren Befehle in diesem Verzeichnis. Öffne `.env` in einem Texteditor.

## 3. Werte in .env eintragen

### Dienste auswählen

Setze `COMPOSE_PROFILES` in `.env` ausdrücklich, auch bei leerer Liste. Verwende Kommas ohne Leerzeichen. Compose und Django lesen dieselbe Liste. Ein einmaliges `--profile` allein aktualisiert die Auswahl im Portal nicht.

- **Standard** startet mit `COMPOSE_PROFILES=review,funktionen`. Das Profil `review` aktiviert den visuellen Vergleich und seine Freigabeprüfung. `funktionen` aktiviert Endpunkte, Mail-Worker, tägliche Bereinigung und Datenquellen. `hugo` baut hochgeladene [Hugo-Projekte](hugo.md) und reserviert dafür bis zu 2 GiB Arbeitsspeicher. Ergänze bei Bedarf auch `editor` oder `statistik`. Mit `COMPOSE_PROFILES=` bleiben fünf Dienste einschließlich separater API und Deployment-Worker.
- **Slim** startet mit `COMPOSE_PROFILES=`. Nur `statistik` ergänzt LogLynx und den kurzlebigen Dienst `geoip`. Slim ignoriert die Standardprofile für Browser, Editor, Hugo und Funktionen. `STATICHUB_WORKERS=deployment,purge` ist voreingestellt. Für Endpunkte, Formularversand und Datenquellen setze `STATICHUB_WORKERS=deployment,purge,functions`. Die Containerzahl bleibt gleich. Behalte `purge` für die tägliche Löschung alter Funktionsprotokolle und abgeschlossener Mail-Jobs bei.
- Für [Datenquellen](datenquellen.md) die erlaubten API-Hosts über `STATICHUB_HTTP_ALLOWED_HOSTS` eintragen, durch Kommas getrennt und ohne URL-Schema. Die Zeitplanung übernimmt der Deployment-Worker.

Prüfe die Liste vor dem Start mit `docker compose config --services`. Das Portal blendet abgewählte Bereiche und Rechte aus. Ein ausgefallener Review-Worker hebt eine konfigurierte Freigabeprüfung nicht auf.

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

Standard und Slim prüfen bei jedem Start die Angaben. PostgreSQL lehnt leere, identische oder noch auf `change-me` gesetzte Passwörter vor der Initialisierung ab. Django prüft vor den Migrationen den Signaturschlüssel (mindestens 50 Zeichen, mindestens fünf verschiedene Zeichen, kein Präfix `django-insecure-`), das interne Token (kein Leerwert oder Platzhalter) und das Fernet-Format. Diese drei Werte müssen sich unterscheiden. Die Prüfung erkennt keine vorhersehbaren Werte, die die Formvorgaben erfüllen. Verwende deshalb die Zufallswerte aus den Befehlen oben.

Bei einem Startfehler zeigt `docker compose logs postgres django` die Ursache. Beachte bei bestehenden Volumes die [Hinweise zum Update](betrieb.md#image-version).

!!! danger "Vor dem ersten Start sichern"
    Bewahre eine geschützte Kopie der `.env` getrennt vom [Datenbank-Backup](betrieb.md#backup-und-restore) auf. Ohne den ursprünglichen Fernet-Schlüssel kannst du gespeicherte Secrets nicht mehr lesen. PostgreSQL übernimmt die Passwörter nur beim ersten Start mit leerem Datenvolume.

### Optionale Umgebungsvariablen

#### KI-Editor

**Ist optional** – Für [Editorprofile](editor.md) enthält `STATICHUB_EDITOR_ENDPOINTS` die exakten API-Basisadressen, durch Kommas getrennt, etwa `https://git.example.org/api/v4,https://model.example.org/v1`. Für Quellrepositorys sind GitHub.com und GitLab.com automatisch freigegeben. Trage nur die HTTPS-Basisadressen für Text- und Bilddienste sowie eigene Git-Server ein. Zugangsdaten gehören ausschließlich in die vorgesehenen Schlüsselfelder im Admin.

Ergänze in der Standardvariante `editor` in `COMPOSE_PROFILES`. Aktualisiere auch den Browserdienst auf dieselbe Image-Version. Die Volumes `editor-ipc`, `hugo-ipc` und `render-ipc` enthalten die jeweiligen Unix-Sockets. Der Editor benötigt kein Release-Volume. Verwende für Updates ebenfalls das Profil `editor` und aktualisiere Worker, Hugo-Dienst und Runner gemeinsam, damit die Socket-Protokolle übereinstimmen.

```bash
docker compose up -d
docker compose ps editor-worker editor-runner editor-hugo browser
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

PostgreSQL legt Datenbank und Anwendungsrolle an. Django führt die Migrationen aus, sammelt statische Dateien und schreibt die Caddy-Konfiguration. Danach starten Caddy und die Worker. Alle ausgewählten Dienste sollten laufen, `postgres` und `django` den Status `healthy` zeigen. Bei Problemen hilft die [Fehlersuche im Betrieb](betrieb.md).

## 5. Ersten Administrator anlegen und anmelden

```bash
docker compose exec django python manage.py createsuperuser
```

Folge den Eingabeaufforderungen. Öffne anschließend deinen Admin-Host im Browser, hier `https://admin.example.com/`. Du solltest ein gültiges Zertifikat sehen und dich mit dem neuen Konto im [Portal](portal.md) anmelden können.

Für einen ersten Test lege eine Website mit passendem DNS-Eintrag im Direktmodus an. Rufe die Domain vor dem ersten Upload auf. Die [Baustellenseite](caddy.md#vor-der-ersten-veroffentlichung) sollte über HTTPS erscheinen. Erzeuge ein Deploy-Token und lade die [Beispielseite](https://github.com/swarnat/statichub2/raw/main/examples/plain-site.zip) wie unter [Deployment und Rollback](deployment.md) beschrieben hoch. Die API liefert HTTP 202. Rufe die Statusadresse bis `completed` ab und prüfe dann die Website. Für weitere Uploads kannst du eine [CI-Pipeline mit curl, Deploy-Image oder BusyBox-Shell einrichten](ci.md). Alle Varianten laufen auf dem CI-Runner. Auf dem StaticHub-Server wird dafür kein weiterer Container eingerichtet. Ersetze den dort verwendeten Beispielhost `api.example.com` durch deinen konfigurierten API-Host.

## Variante oder Profile wechseln

1. Uploads pausieren, laufende Jobs abschließen lassen, offene Entwürfe prüfen und ein [Backup](betrieb.md) erstellen. Beim Abschalten von `review` entfällt der visuelle Pflichtvergleich auch für bestehende Entwürfe.
2. Mit der bisherigen Datei und den bisherigen Profilen `docker compose down` ausführen. Bei früher über die Kommandozeile aktivierten Profilen `docker compose --profile '*' down` verwenden. **Niemals `-v` hinzufügen.**
3. Bei einem Variantenwechsel die gewünschte Vorlage aus Schritt 2 als `docker-compose.yml` speichern. Für Standard auch `seccomp_profile.json` herunterladen. Die vorhandene `.env`, sämtliche Schlüssel und den Projektnamen `statichub-prod` beibehalten. Die Auswahl aus Schritt 3 anpassen.
4. `docker compose config --services`, `docker compose pull`, `docker compose up -d` und `docker compose ps` ausführen. Beide Varianten nutzen dieselben Daten- und Zertifikatsvolumes. Prüfe die Live-Seite, die Vorschau und einen Testupload. Nach dem Wiederaktivieren optionaler Dienste auch gespeicherte Einstellungen, offene Mail-Jobs und Zeitpläne kontrollieren.

## Updates einspielen

**Beim ersten Update auf die neue Standardvorlage** vor dem Start `COMPOSE_PROFILES=review,funktionen` in der bestehenden `.env` ergänzen. Bisher genutzte Profile wie `statistik` und `editor` anhängen. Ohne Angabe stoppt Compose, damit die visuelle Freigabeprüfung nicht versehentlich entfällt.

Beim ersten Wechsel zum domainbezogenen Speicher ein Wartungsfenster einplanen. Uploads pausieren und die Jobs abschließen lassen. Vor dem Update Compose-Datei und Restore-Skript aktualisieren und die Datensicherung prüfen. Alte und neue Artefakte liegen zunächst parallel auf dem Volume. Plane zusätzlich Platz für die Daten jeder Domain und die größte entpackte Revision ein. Stoppe vor der Migration die bisherigen Worker und die API mit `docker compose down` nach dem Backup. Verzichte auf `-v`.

Der Django-Start übernimmt bestehende Revisionen per `scope_artifacts`. Er prüft alte Inhalte und Kopien, erstellt je Domain eigene Hardlinks und ersetzt jeden Revisionsverweis atomar. Bei Template-Revisionen prüft der Start auch [Originalarchiv, Eingabedaten und Ausgabe](betrieb.md). Plane Platz für eine Archivkopie und die entpackten Quellen ein. Bei Fehlern die Logs mit `docker compose logs django` prüfen, die Ursache beheben und den Start wiederholen. Bereits übernommene Artefakte bleiben erhalten. Die ursprünglichen globalen Webroots bleiben zur Sicherheit liegen. Nach der Migration `docker compose exec django python manage.py verify_restore` ausführen und die Live- und Draft-Seiten prüfen.

Erstelle zuerst ein [Backup](betrieb.md#backup-und-restore). Behalte deine `.env` und führe im Installationsverzeichnis diese Befehle aus.

```bash
docker compose pull django
docker compose up -d
docker compose ps
```

In der Standardvariante vor dem Update die Compose-Datei und das [Seccomp-Profil](https://github.com/swarnat/statichub2/blob/main/deploy/seccomp_profile.json) gemeinsam aktualisieren. Die CI muss ab jetzt den Auftragsstatus prüfen. Caddy nach der Migration neu starten, damit die neuen API-Routen greifen.

**Übernimm eine neue Compose-Datei immer zusammen mit dem neuen Image**, also nach `docker compose pull django`. Die aktuelle Vorlage steuert Caddy über einen Socket, den ältere Images nicht kennen: Mit altem Image und neuer Datei kommen Änderungen an Domains nicht bei Caddy an. Umgekehrt läuft das neue Image mit der bisherigen Datei weiter, dann aber ohne begrenzte Logs und ohne die eingeschränkten Systemrechte. Sichere eigene Änderungen an der Datei und lade auch `restore.sh` neu. Beim Update werden alle Container neu erstellt, ihre bisherigen Logs entfallen.

Django und die Worker verwenden dasselbe Image. Prüfe bei Änderungen an der Compose-Datei oder neuen Umgebungsvariablen auch die [aktuellen Vorlagen](https://github.com/swarnat/statichub2/tree/main/deploy).

## Daten und Volumes

Alle Daten liegen in benannten Docker-Volumes (Projektname `statichub-prod`). Ein `docker compose down` löscht sie nicht. **`docker compose down -v` löscht sie.**

| Volume | Inhalt |
|---|---|
| `statichub-prod_pgdata` | PostgreSQL-Daten |
| `statichub-prod_releases` | Artefakte, Originalarchive von Template- und Hugo-Projekten, Revisionen und Live-Zeiger aller Domains |
| `statichub-prod_reviews` | Screenshots und Review-Ergebnisse |
| `statichub-prod_hugo-build-ipc` | Unix-Socket für den Hugo-Dienst (nur mit Profil `hugo`) |
| `statichub-prod_render-ipc` | Unix-Socket für den Browser |
| `statichub-prod_static` | statische Dateien des Portals und Baustellenseite |
| `statichub-prod_caddy-config` | von StaticHub erzeugte Caddyfile |
| `statichub-prod_caddy-admin` | Socket, über den Django die Konfiguration von Caddy neu lädt |
| `statichub-prod_caddy-data` | Zertifikate und ACME-Konto von Caddy |
| `statichub-prod_accesslog` | Access-Log von Caddy, mit Auslieferungsknoten auch deren Zugriffe |
| `statichub-prod_loglynx-data` | Statistik-Datenbank (nur mit Statistik) |
| `statichub-prod_geoip` | Länderdatenbank, wird bei Bedarf neu geladen (nur mit Statistik) |

## Optional: Auslieferungsknoten

Weitere Server können die veröffentlichten Websites ausliefern, damit sie bei einem Ausfall erreichbar bleiben. Einrichtung unter [Auslieferungsknoten](knoten.md).

## Optional: Statistik

Die Zugriffsstatistik ergänzt den Dienst `geoip`, der beim Start die [Länderdatenbank](statistik.md#lander) lädt und sich beendet, und einen dauerhaften Container mit dem Image `swarnat/loglynx:latest` (LogLynx mit Statusfilter). Ein anderes Image setzt optional `STATICHUB_LOGLYNX_IMAGE` in `.env`. Siehe [Statistik](statistik.md).

Ergänze `statistik` in `COMPOSE_PROFILES` gemäß [Profilwechsel](#variante-oder-profile-wechseln).
