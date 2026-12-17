# Setup auf einem Server

StaticHub läuft ausschließlich in Docker-Containern, verwaltet mit Docker Compose. Alle Daten liegen in Docker-Volumes. Diese Seite führt von einem leeren Server zu einer laufenden Installation. Alle Hostnamen (`example.net`), Passwörter und Schlüssel sind Platzhalter.

## Voraussetzungen

| Was | Hinweis |
|---|---|
| Server (VM) | Linux, 2 vCPU, 8 GB RAM, genug Plattenplatz für alle Revisionen |
| Docker Engine ab 24 mit Compose-Plugin (`docker compose`) | [Installationsanleitung](https://docs.docker.com/engine/install/) |
| Git | zum Abrufen des Repositorys |
| Port 80 und 443 aus dem Internet erreichbar | Caddy holt damit die Zertifikate |
| DNS-Einträge | `admin.`, `api.` und je Website-Domain auf den Server, dazu `*.preview.` als Wildcard (siehe [Caddy, TLS und DNS](caddy.md)) |

## 1. Repository holen

```bash
git clone https://github.com/swarnat/statichub2.git
cd statichub2/deploy
```

Alle folgenden Befehle laufen im Ordner `deploy/`. Dort liegen `compose.yaml` und deine `.env`.

## 2. Konfiguration anlegen

```bash
cp env.example .env
chmod 600 .env
```

Trage in `.env` ein:

| Variable | Wert |
|---|---|
| `STATICHUB_ADMIN_HOST`, `STATICHUB_API_HOST`, `STATICHUB_REVIEW_HOST`, `STATICHUB_PREVIEW_DOMAIN` | deine Hostnamen |
| `STATICHUB_ACME_EMAIL` | Kontaktadresse für Let's Encrypt |
| `DJANGO_SECRET_KEY`, `STATICHUB_INTERNAL_TOKEN`, `POSTGRES_PASSWORD`, `STATICHUB_DB_PASSWORD` | Zufallswerte: `openssl rand -hex 32` (bei den Passwörtern nur Hex-Zeichen, sie stehen in einer URL) |
| `STATICHUB_SECRETS_KEY` | Fernet-Schlüssel, Befehl unten |

Den Fernet-Schlüssel (`STATICHUB_SECRETS_KEY`) erzeugst du im nächsten Schritt, sobald das Image gebaut ist. Setze bis dahin den Platzhalter `change-me` stehen.

!!! danger "Schlüssel sichern"
    Wer `STATICHUB_SECRETS_KEY` verliert, verliert alle gespeicherten Secrets. Die Datei `.env` gehört nie ins Repository. Lege eine Kopie getrennt vom Datenbank-Backup ab (siehe [Betrieb](betrieb.md#backup-und-restore)).

## 3. Image bauen und Schlüssel erzeugen

```bash
docker compose build
docker compose run --rm --no-deps --entrypoint python django \
  -c "from apps.functions.crypto import generate_key; print(generate_key())"
```

Trage die ausgegebene Zeile als `STATICHUB_SECRETS_KEY` in `.env` ein.

## 4. Starten

```bash
docker compose up -d
```

Beim ersten Start legt PostgreSQL die Datenbank und eine Rolle ohne Superuser-Rechte an. Der Django-Container führt die Migrationen aus, sammelt die statischen Dateien und schreibt die Caddy-Konfiguration. Erst danach starten Worker und Caddy.

| Container | Aufgabe |
|---|---|
| `postgres` | Datenbank |
| `django` | Portal, Deploy-API, interne Endpunkte (gunicorn) |
| `review-worker` | visueller Review mit Chromium |
| `function-worker` | Mail-Zustellung der Funktionen |
| `purge` | löscht täglich alte Funktionsprotokolle und erledigte Mail-Jobs |
| `caddy` | HTTPS, Auslieferung der Websites, einziger Dienst mit veröffentlichten Ports |

Prüfen:

```bash
docker compose ps        # alle Dienste "running", django und postgres "healthy"
```

## 5. Administrator anlegen

```bash
docker compose exec django python manage.py createsuperuser
```

## 6. Erste Schritte im Portal

1. `https://admin.example.net/` öffnen und anmelden. Das Zertifikat holt Caddy beim ersten Aufruf, wenn der DNS-Eintrag stimmt.
2. Eine Domain anlegen. Caddy übernimmt die Änderung selbst (die Konfiguration wird erst geprüft, dann geladen) und holt das Zertifikat der neuen Domain.
3. Ein Deploy-Token erzeugen, im Portal oder mit `docker compose exec django python manage.py issue_deploy_token <hostname> <name>` (Details unter [Deployment und Rollback](deployment.md)).
4. Ein Beispiel-Archiv hochladen, zum Beispiel `examples/plain-site.zip` aus dem Repository, und die Domain im Browser öffnen.

## 7. Abnahme

| Prüfung | Erwartet |
|---|---|
| `docker compose ps` | alle Dienste `running`, `django` und `postgres` `healthy` |
| Portal im Browser | Anmeldeseite mit gültigem Zertifikat |
| Deployment per `curl` | Antwort mit Revision, Domain zeigt den neuen Stand |
| `docker compose exec django python manage.py verify_restore` | „Alles konsistent“ |
| `./backup.sh /backup/statichub` | drei Dateien plus Prüfsummen |

## Daten und Volumes

Alle Daten liegen in benannten Docker-Volumes (Projektname `statichub-prod`). Ein `docker compose down` löscht sie nicht. **`docker compose down -v` löscht sie.**

| Volume | Inhalt |
|---|---|
| `statichub-prod_pgdata` | PostgreSQL-Daten |
| `statichub-prod_releases` | Artefakte, Revisionen und Live-Zeiger aller Domains |
| `statichub-prod_reviews` | Screenshots und Review-Ergebnisse |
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

## Updates einspielen

```bash
cd statichub2
git pull --ff-only
cd deploy
docker compose build
docker compose up -d
```

Der Django-Container führt die Migrationen beim Start aus. Die Websites bleiben erreichbar: Deployments wechseln nur den Live-Zeiger, und Caddy läuft weiter, solange sein Container nicht neu erstellt wird. Siehe [Betrieb](betrieb.md#neustart).

!!! note "Nicht auf dem Zielserver abgenommen"
    Image, Compose-Stack, Deployment, Reload von Caddy, Chromium im Worker, Backup und Restore wurden lokal mit Docker getestet. Der Betrieb mit echten Domains und echten Zertifikaten auf dem Zielserver steht noch aus. Rückmeldungen zu Abweichungen gehören direkt in diese Seite.
