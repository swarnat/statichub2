# Betrieb

Alle Dienste laufen als systemd-Units auf einer VM (2 vCPU, 8 GB RAM), ohne Container für die Websites. Beispiele liegen im Repository unter `deploy/`.

| Dienst | Aufgabe | Unit |
|---|---|---|
| PostgreSQL | Datenbank (lokaler Dienst) | Paketdienst |
| Caddy | TLS, statische Dateien, Reverse Proxy | Paketdienst, Konfiguration von StaticHub erzeugt |
| Django (gunicorn) | Portal, Deploy-API, interne Endpunkte | `statichub-django.service` |
| Review-Worker | Playwright, visueller Review | `statichub-review-worker.service` |
| Funktions-Worker | E-Mail-Zustellung | `statichub-function-worker.service` |
| LogLynx | liest das Access-Log, interne Statistik-API | `statichub-loglynx.service` |
| Aufräumen | löscht alte Funktionsprotokolle und erledigte Mail-Jobs | `statichub-purge.timer` |

Django und LogLynx lauschen nur auf `127.0.0.1`. Caddy liest die Release-Dateien nur lesend, Django verwaltet die Schreibzugriffe (`/var/lib/statichub`).

## Einrichtung

Die vollständige Anleitung steht unter [Setup auf einem Server](setup.md). Hier die Kurzfassung:

1. Benutzer `statichub` (und `loglynx`) anlegen, Verzeichnisse `/opt/statichub`, `/var/lib/statichub`, `/var/log/statichub`, `/etc/statichub` anlegen.
2. Abhängigkeiten installieren: `uv sync --no-dev` und `uv run playwright install --with-deps chromium` (mit `PLAYWRIGHT_BROWSERS_PATH=/var/lib/statichub/browsers`).
3. `deploy/systemd/statichub.env.example` nach `/etc/statichub/statichub.env` kopieren, Werte setzen, Modus `0640`, Gruppe `statichub`. **Die Datei gehört nie ins Repository.**
4. Schlüssel erzeugen:
   ```bash
   uv run python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
   uv run python -c "from apps.functions.crypto import generate_key; print(generate_key())"
   ```
   Der zweite Wert ist `STATICHUB_SECRETS_KEY`. Wer ihn verliert, verliert alle Secrets.
5. Datenbank und Rolle anlegen (siehe unten), dann `manage.py migrate` und `manage.py collectstatic`.
6. Units nach `/etc/systemd/system/` kopieren, `systemctl daemon-reload`, `systemctl enable --now statichub-django statichub-review-worker statichub-function-worker`.
7. Ersten Admin anlegen: `manage.py createsuperuser`. Danach im Portal Domains anlegen. Mit `STATICHUB_CADDY_AUTO_SYNC=true` übernimmt Caddy jede Änderung der Domainliste validiert.

### Datenbankrolle für Django

Django bekommt eine eigene Rolle ohne Superuser-Rechte, Passwort nur aus der Laufzeitumgebung:

```sql
CREATE ROLE statichub_app LOGIN PASSWORD '<aus der Laufzeitumgebung>' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE statichub OWNER statichub_app;
REVOKE ALL ON DATABASE statichub FROM PUBLIC;
```

Die Rolle ist Eigentümerin der Datenbank, weil Migrationen Tabellen anlegen. Für lokale Entwicklung und Tests braucht die Rolle zusätzlich `CREATEDB` (pytest legt eine Testdatenbank an).

### Caddy

`deploy/caddy/Caddyfile.example` zeigt die erzeugte Konfiguration. Pfad und Binary stehen in `STATICHUB_CADDY_CONFIG` und `STATICHUB_CADDY_BIN`. Caddy braucht außerdem `STATICHUB_INTERNAL_TOKEN` in seiner Umgebung (zum Beispiel über ein Drop-in `systemctl edit caddy` mit `EnvironmentFile=/etc/statichub/statichub.env`), weil die erzeugte Konfiguration das Token für interne Aufrufe und das TLS-Freigabe-Endpunkt nutzt.

## Neustart

| Was | Befehl | Wirkung |
|---|---|---|
| Neues Website-Deployment | nichts | Der Live-Zeiger wechselt atomar, kein Reload |
| Domainliste oder Statistik-Schalter geändert | automatisch (`CADDY_AUTO_SYNC`) oder `manage.py sync_caddy` | Konfiguration wird validiert, erst dann geladen |
| Django neu starten | `systemctl restart statichub-django` | laufende Requests werden im Rahmen des Timeouts abgeschlossen |
| Worker neu starten | `systemctl restart statichub-review-worker statichub-function-worker` | SIGTERM beendet den laufenden Job zuerst. Hängende Review-Jobs werden neu eingereiht, hängende Mail-Jobs als „Ausgang unklar“ markiert |
| Nach Anwendungsupdate | `uv sync --no-dev && manage.py migrate && systemctl restart statichub-django statichub-*-worker` | |
| Nach einem Absturz | `manage.py reconcile_releases` | gleicht Datenbank und Live-Zeiger an |

Reihenfolge nach einem Neustart der VM: PostgreSQL, Django, Worker, Caddy, LogLynx. Die Units ordnen das über `After=`.

## Backup und Restore

Gesichert werden drei Dinge: die PostgreSQL-Datenbank, die Release-Dateien (`STATICHUB_RELEASE_ROOT`) und der **Anwendungsschlüssel** (`/etc/statichub/statichub.env` mit `DJANGO_SECRET_KEY` und `STATICHUB_SECRETS_KEY`).

```bash
sudo -u statichub deploy/backup.sh /backup/statichub
```

Es entstehen `db-<Zeit>.dump`, `releases-<Zeit>.tar`, `keys-<Zeit>.env` und eine Prüfsummendatei. **Bewahre `keys-*.env` getrennt von den anderen Dateien auf** (zum Beispiel verschlüsselt an einem anderen Ort), sonst liegt der Schlüssel neben den verschlüsselten Secrets. Ohne den passenden Schlüssel sind alle Secrets nach einem Restore unbrauchbar.

Die Datenbank wird vor den Dateien gesichert. Artefakte sind unveränderlich und kommen nur hinzu, die Dateien enthalten also mindestens alles, worauf die Datenbank zeigt.

### Restore

1. Dienste stoppen: `systemctl stop statichub-django statichub-review-worker statichub-function-worker`.
2. `keys-<Zeit>.env` nach `/etc/statichub/statichub.env` zurückspielen.
3. Leere Datenbank mit der Django-Rolle bereitstellen.
4. ```bash
   deploy/restore.sh /backup/statichub <Zeit>
   ```
   Das Skript prüft die Prüfsummen, spielt Datenbank und Dateien zurück, gleicht Live-Zeiger an (`reconcile_releases`) und prüft den Zusammenhang.
5. Dienste starten und `manage.py sync_caddy` ausführen.

### Restore prüfen

`manage.py verify_restore` ändert nichts und prüft:

- Jede Revision hat ihr Artefakt im Release-Speicher.
- Jeder Live-Zeiger zeigt auf die Revision, die die Datenbank als live führt, und auf ein vorhandenes Artefakt.
- Alle Secrets lassen sich mit dem vorhandenen Schlüssel entschlüsseln (ohne Wertausgabe).

Das Ergebnis ist ein Exit-Code ungleich 0 bei Problemen. Führe die Prüfung nach jedem Restore und regelmäßig im Betrieb aus.

## Fehlersuche

| Symptom | Prüfen |
|---|---|
| Portal nicht erreichbar | `systemctl status statichub-django`, `journalctl -u statichub-django -n 100` |
| Deployment gibt 401 | Token der Domain prüfen, Token gelten nur für ihre Domain |
| Deployment gibt 507 | freier Platz unter `STATICHUB_RELEASE_ROOT` (`STATICHUB_MIN_FREE_BYTES`) |
| Website zeigt alten Stand | `manage.py reconcile_releases`, `verify_restore` |
| Review bleibt „Wartet“ | `systemctl status statichub-review-worker`, Chromium installiert? (`playwright install`) |
| Mails kommen nicht an | Mail-Jobs im Tab „Funktionen“ ansehen: „Ausgang unklar“ nie blind wiederholen, erst im Mailserver nachsehen |
| Endpunkt antwortet 503 | Fehlercode in der Antwort: `secret_missing`, `secret_disabled`, `secret_unreadable`, `function_misconfigured` |
| Statistik fehlt | siehe [Statistik](statistik.md) |
| Caddy lädt nicht | `manage.py sync_caddy --print > /tmp/Caddyfile && caddy validate --config /tmp/Caddyfile --adapter caddyfile` |

!!! note "Nicht auf der Ziel-VM geprüft"
    Die Units wurden mit `systemd-analyze verify` geprüft und Backup/Restore wurde gegen eine lokale PostgreSQL-16-Instanz durchgespielt. Ein Betrieb unter systemd mit echten Benutzern, die Chromium-Sandbox des Review-Workers unter den Schutzeinstellungen der Unit sind auf der Ziel-VM noch abzunehmen. LogLynx selbst wurde lokal im Docker-Image mit echtem Caddy geprüft (siehe [Statistik](statistik.md)).
