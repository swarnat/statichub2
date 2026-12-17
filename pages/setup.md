# Setup auf einem Server

Diese Seite führt von einer leeren VM zu einer laufenden StaticHub-Installation. Sie richtet sich an Plattform-Admins. Alle Hostnamen (`example.net`), Passwörter und Schlüssel sind Platzhalter, die du durch eigene Werte ersetzt.

Zielumgebung: Debian 12 oder Ubuntu 24.04, 2 vCPU, 8 GB RAM, ausreichend Plattenplatz für alle Revisionen (Richtwert: `STATICHUB_MIN_FREE_BYTES`, Standard 512 MB, ist die Untergrenze für Uploads). Alle Befehle laufen als `root` oder mit `sudo`.

## 1. Voraussetzungen

| Was | Warum |
|---|---|
| DNS-Einträge `admin.`, `api.`, `review.` (nur intern) und ein Wildcard `*.preview.` auf die VM | siehe [Caddy, TLS und DNS](caddy.md) |
| Port 80 und 443 aus dem Internet erreichbar | ACME-Zertifikate |
| Ein Mailserver (SMTP) | nur für die Funktion `send_mail.v1` |
| Python 3.12, [uv](https://docs.astral.sh/uv/), Git | Anwendung |
| PostgreSQL 16 | Datenbank |
| Caddy 2 | HTTPS und Auslieferung |
| LogLynx | nur für die Statistik, optional |

```bash
apt update
apt install -y git postgresql caddy python3.12 curl
curl -LsSf https://astral.sh/uv/install.sh | sh   # oder uv aus dem Paketmanager
```

Das Caddy-Paket startet Caddy mit einer Beispielkonfiguration. Das ist unkritisch, StaticHub ersetzt sie in Schritt 8.

## 2. Benutzer und Verzeichnisse

```bash
useradd --system --create-home --home-dir /var/lib/statichub --shell /usr/sbin/nologin statichub
useradd --system --create-home --home-dir /var/lib/loglynx --shell /usr/sbin/nologin loglynx   # nur mit Statistik
install -d -o statichub -g statichub -m 0755 /opt/statichub /var/lib/statichub/releases /var/lib/statichub/reviews /var/lib/statichub/browsers
install -d -o statichub -g statichub -m 0750 /etc/statichub
install -d -o statichub -g statichub -m 0755 /var/log/statichub
usermod -aG statichub caddy
```

`caddy` bekommt Leserechte auf Release-Dateien und statische Dateien über die Gruppe `statichub`. Caddy schreibt nur das Access-Log. Läuft Caddy mit einem anderen Benutzer, passe `usermod` entsprechend an. Prüfe, dass der Benutzer in `/var/log/statichub` schreiben darf (zum Beispiel `chmod g+w` auf das Verzeichnis).

## 3. Anwendung installieren

```bash
sudo -u statichub git clone https://github.com/swarnat/statichub2.git /opt/statichub
cd /opt/statichub
sudo -u statichub uv sync --no-dev
sudo -u statichub env PLAYWRIGHT_BROWSERS_PATH=/var/lib/statichub/browsers \
    /opt/statichub/.venv/bin/playwright install-deps chromium   # als root nötig, installiert Systembibliotheken
sudo -u statichub env PLAYWRIGHT_BROWSERS_PATH=/var/lib/statichub/browsers \
    /opt/statichub/.venv/bin/playwright install chromium
```

Der Review-Worker braucht Chromium. Ohne diesen Schritt bleiben Reviews im Status „Wartet“.

## 4. Datenbank

```bash
sudo -u postgres psql <<'SQL'
CREATE ROLE statichub_app LOGIN PASSWORD '<starkes Passwort>' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE statichub OWNER statichub_app;
REVOKE ALL ON DATABASE statichub FROM PUBLIC;
SQL
```

PostgreSQL lauscht standardmäßig nur lokal. Das lässt du so.

## 5. Konfiguration

```bash
install -m 0640 -o statichub -g statichub /opt/statichub/deploy/systemd/statichub.env.example /etc/statichub/statichub.env
```

Trage in `/etc/statichub/statichub.env` ein:

| Variable | Wert |
|---|---|
| `DJANGO_SECRET_KEY` | zufälliger Schlüssel (Befehl unten) |
| `STATICHUB_SECRETS_KEY` | Fernet-Schlüssel für die Funktions-Secrets (Befehl unten) |
| `STATICHUB_INTERNAL_TOKEN` | zufälliges Token, Django und Caddy lesen denselben Wert |
| `DATABASE_URL` | `postgres://statichub_app:<Passwort>@127.0.0.1:5432/statichub` |
| `DJANGO_ALLOWED_HOSTS`, `STATICHUB_ADMIN_HOST`, `STATICHUB_API_HOST`, `STATICHUB_REVIEW_HOST`, `STATICHUB_PREVIEW_DOMAIN` | deine Hostnamen |
| `STATICHUB_ACME_EMAIL` | Kontaktadresse für Let's Encrypt |
| `STATICHUB_SMTP_HOST`, `STATICHUB_SMTP_PORT`, `STATICHUB_SMTP_STARTTLS` | Mailserver (`STARTTLS=true` für jeden Server außerhalb der VM) |

```bash
cd /opt/statichub
sudo -u statichub .venv/bin/python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
sudo -u statichub .venv/bin/python -c "from apps.functions.crypto import generate_key; print(generate_key())"
openssl rand -hex 32     # für STATICHUB_INTERNAL_TOKEN
```

!!! danger "Schlüssel sichern"
    Wer `STATICHUB_SECRETS_KEY` verliert, verliert alle gespeicherten Secrets. Lege den Schlüssel getrennt vom Datenbank-Backup ab (siehe [Betrieb](betrieb.md#backup-und-restore)). Die Datei gehört nie ins Repository.

Alle weiteren Variablen mit ihren Standardwerten sind in den Seiten [Caddy](caddy.md), [Funktionen](funktionen.md), [Visueller Review](review.md) und [Statistik](statistik.md) beschrieben.

## 6. Datenbank vorbereiten

```bash
cd /opt/statichub
set -a; . /etc/statichub/statichub.env; set +a
export DJANGO_SETTINGS_MODULE=config.settings.prod
sudo -E -u statichub .venv/bin/python manage.py migrate
sudo -E -u statichub .venv/bin/python manage.py collectstatic --noinput
sudo -E -u statichub .venv/bin/python manage.py createsuperuser
```

`collectstatic` schreibt nach `/opt/statichub/var/static`. Caddy liefert diese Dateien direkt aus, der Benutzer `caddy` muss sie lesen dürfen.

## 7. Dienste einrichten

```bash
cp /opt/statichub/deploy/systemd/statichub-{django,review-worker,function-worker,purge}.service /etc/systemd/system/
cp /opt/statichub/deploy/systemd/statichub-purge.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now statichub-django statichub-review-worker statichub-function-worker statichub-purge.timer
```

Prüfen:

```bash
systemctl status statichub-django statichub-review-worker statichub-function-worker
curl -s -H 'Host: admin.example.net' -H 'X-Forwarded-Proto: https' http://127.0.0.1:8000/healthz   # erwartet: {"status": "ok"}
```

## 8. Caddy anbinden

Caddy braucht das interne Token in seiner Umgebung und darf die Konfiguration nicht mehr aus dem Paket beziehen:

```bash
systemctl edit caddy
```

```ini
[Service]
EnvironmentFile=/etc/statichub/statichub.env
```

`STATICHUB_CADDY_BIN`, `STATICHUB_CADDY_CONFIG` (`/etc/caddy/Caddyfile`) und `STATICHUB_CADDY_AUTO_SYNC=true` stehen bereits in der Beispieldatei. Danach:

```bash
sudo -E -u statichub .venv/bin/python manage.py sync_caddy --print    # Ergebnis ansehen
sudo -E -u statichub .venv/bin/python manage.py sync_caddy            # prüfen, schreiben, laden
```

Der Benutzer `statichub` muss `/etc/caddy/Caddyfile` schreiben dürfen (zum Beispiel `chown statichub:caddy` und Modus `0640`). `sync_caddy` ruft `caddy validate` und `caddy reload` auf, der Reload läuft über die Admin-Schnittstelle von Caddy auf `localhost:2019`. Ein Fehler bricht mit einer klaren Meldung ab, der laufende Stand bleibt dann erhalten.

## 9. Statistik (optional)

LogLynx liest das Access-Log von Caddy. Installation und Konfiguration stehen auf der Seite [Statistik](statistik.md). Die Units liegen unter `deploy/systemd/statichub-loglynx.service` und `loglynx.env.example`.

## 10. Erste Schritte im Portal

1. `https://admin.example.net/` öffnen und mit dem Superuser anmelden.
2. Eine Domain anlegen. Danach `sync_caddy` (bei `CADDY_AUTO_SYNC=true` automatisch). Caddy holt das Zertifikat, sobald der DNS-Eintrag stimmt.
3. Ein Deploy-Token für die Domain erzeugen, im Portal oder mit `manage.py issue_deploy_token` (Details unter [Deployment und Rollback](deployment.md)).
4. Ein Beispiel-Archiv hochladen, zum Beispiel `examples/` aus dem Repository, und die Domain im Browser prüfen.

## 11. Abnahme

| Prüfung | Erwartet |
|---|---|
| `systemctl is-active statichub-django statichub-review-worker statichub-function-worker` | dreimal `active` |
| `curl -s -H 'Host: admin.example.net' -H 'X-Forwarded-Proto: https' http://127.0.0.1:8000/healthz` | `{"status": "ok"}` |
| Portal im Browser | Anmeldeseite mit gültigem Zertifikat |
| Deployment per `curl` | Antwort mit Revision, Domain zeigt den neuen Stand |
| `manage.py verify_restore` | Exit-Code 0 |
| Backup: `deploy/backup.sh /backup/statichub` | drei Dateien plus Prüfsummen |

## Updates einspielen

```bash
cd /opt/statichub
sudo -u statichub git pull --ff-only
sudo -u statichub uv sync --no-dev
sudo -E -u statichub .venv/bin/python manage.py migrate
sudo -E -u statichub .venv/bin/python manage.py collectstatic --noinput
systemctl restart statichub-django statichub-review-worker statichub-function-worker
```

Wirkung auf laufende Websites: keine. Deployments wechseln nur den Live-Zeiger. Siehe [Betrieb](betrieb.md#neustart).

!!! note "Nicht auf einer echten VM abgenommen"
    Die Befehle folgen den Units und Skripten im Repository, die einzeln geprüft wurden (`systemd-analyze verify`, Backup/Restore gegen PostgreSQL 16). Die vollständige Anleitung auf einer frischen VM durchzuspielen steht noch aus. Rückmeldungen zu Abweichungen gehören direkt in diese Seite.
