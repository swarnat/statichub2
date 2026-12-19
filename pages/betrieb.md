# Betrieb

Alle Dienste laufen als Docker-Container auf einer VM (2 vCPU, 8 GB RAM), verwaltet mit Docker Compose. Die Einrichtung steht unter [Setup auf einem Server](setup.md). Alle Befehle auf dieser Seite laufen im Ordner `deploy/` des Repositorys.

| Container | Aufgabe |
|---|---|
| `postgres` | Datenbank |
| `caddy` | TLS, statische Dateien, Reverse Proxy, einziger Dienst mit veröffentlichten Ports |
| `django` | Portal, Deploy-API, interne Endpunkte (gunicorn) |
| `review-worker` | Playwright, visueller Review |
| `function-worker` | E-Mail-Zustellung |
| `purge` | löscht täglich alte Funktionsprotokolle und erledigte Mail-Jobs |
| `loglynx` | optional, liest das Access-Log, interne Statistik-API (Profil `statistik`) |

Außer Caddy veröffentlicht kein Container einen Port. Die Dienste erreichen sich im internen Docker-Netz. Caddy liest die Release-Dateien nur lesend, Django verwaltet die Schreibzugriffe.

## Neustart

| Was | Befehl | Wirkung |
|---|---|---|
| Neues Website-Deployment | nichts | Der Live-Zeiger wechselt atomar, kein Reload |
| Domainliste oder Statistik-Schalter geändert | automatisch (`CADDY_AUTO_SYNC`) oder `docker compose exec django python manage.py sync_caddy` | Konfiguration wird validiert, erst dann geladen |
| Django neu starten | `docker compose restart django` | laufende Requests werden im Rahmen des Timeouts abgeschlossen |
| Worker neu starten | `docker compose restart review-worker function-worker` | SIGTERM beendet den laufenden Job zuerst (Wartezeit bis 5 Minuten). Hängende Review-Jobs werden neu eingereiht, hängende Mail-Jobs als „Ausgang unklar“ markiert |
| Nach Anwendungsupdate | `docker compose build && docker compose up -d` | Migrationen laufen beim Start von `django` |
| Nach einem Absturz | `docker compose exec django python manage.py reconcile_releases` | gleicht Datenbank und Live-Zeiger an |

Die Container starten nach einem Neustart der VM von selbst (`restart: unless-stopped`). Die Reihenfolge regeln die Abhängigkeiten: PostgreSQL, Django, Worker und Caddy.

## Automatische Veröffentlichung des Images

Die GitHub Action `Docker Image veröffentlichen` (`.github/workflows/docker-publish.yml`) baut das Image und lädt es auf Docker Hub:

| Auslöser | Ergebnis auf Docker Hub |
|---|---|
| Merge in `main` | `swarnat/statichub:latest` |
| Git-Tag, zum Beispiel `v1.2.0` | `swarnat/statichub:v1.2.0` (derselbe Name wie der Tag) |

Pull Requests lösen nichts aus. Voraussetzung sind zwei Secrets im GitHub-Repository (Settings → Secrets and variables → Actions): `DOCKERHUB_USERNAME` und `DOCKERHUB_TOKEN`. Das Token ist ein Docker-Hub-Zugriffstoken mit Schreibrechten nur für `swarnat/statichub`. Es steht nie im Repository.

Einen Release erstellst du mit einem Tag auf einem Stand von `main`:

```bash
git tag v1.2.0 && git push origin v1.2.0
```

Auf dem Server legst du die Version in `deploy/.env` nicht fest: `docker compose pull django` holt `latest`. Für eine bestimmte Version setzt du das Image in `deploy/compose.yaml` auf den Tag.

## Backup und Restore

Gesichert werden drei Dinge: die PostgreSQL-Datenbank, das Volume `releases` und der **Anwendungsschlüssel** (die Datei `deploy/.env` mit `DJANGO_SECRET_KEY` und `STATICHUB_SECRETS_KEY`).

```bash
./backup.sh /backup/statichub
```

Es entstehen `db-<Zeit>.dump`, `releases-<Zeit>.tar`, `keys-<Zeit>.env` und eine Prüfsummendatei. **Bewahre `keys-*.env` getrennt von den anderen Dateien auf** (zum Beispiel verschlüsselt an einem anderen Ort), sonst liegt der Schlüssel neben den verschlüsselten Secrets. Ohne den passenden Schlüssel sind alle Secrets nach einem Restore unbrauchbar.

Die Datenbank wird vor den Dateien gesichert. Artefakte sind unveränderlich und kommen nur hinzu, die Dateien enthalten also mindestens alles, worauf die Datenbank zeigt. Die Zertifikate von Caddy (Volume `caddy-data`) gehören nicht zum Backup: Caddy holt sie nach einem Restore neu.

### Restore

1. Dienste stoppen: `docker compose down`. Die Volumes bleiben erhalten. Auf einem neuen Server startest du mit leeren Volumes.
2. `keys-<Zeit>.env` als `deploy/.env` zurückspielen.
3. ```bash
   ./restore.sh /backup/statichub <Zeit>
   ```
   Das Skript prüft die Prüfsummen und dass `.env` zum Backup passt, startet nur PostgreSQL, spielt Datenbank und Dateien zurück, gleicht Live-Zeiger an (`reconcile_releases`) und prüft den Zusammenhang.
4. Dienste starten: `docker compose up -d`.

### Restore prüfen

`docker compose exec django python manage.py verify_restore` ändert nichts und prüft:

- Jede Revision hat ihr Artefakt im Release-Speicher.
- Jeder Live-Zeiger zeigt auf die Revision, die die Datenbank als live führt, und auf ein vorhandenes Artefakt.
- Alle Secrets lassen sich mit dem vorhandenen Schlüssel entschlüsseln (ohne Wertausgabe).

Das Ergebnis ist ein Exit-Code ungleich 0 bei Problemen. Führe die Prüfung nach jedem Restore und regelmäßig im Betrieb aus.

## Image veröffentlichen

Das Image heißt `swarnat/statichub:latest`. Es gibt nur diesen einen Tag. Wer ein Image veröffentlichen darf, meldet sich vorher mit `docker login` an und führt im Wurzelverzeichnis des Repositorys aus:

```bash
make push      # baut das Image und lädt es auf Docker Hub
make build     # nur bauen
```

Auf dem Server holt `docker compose pull django` das veröffentlichte Image anstelle von `docker compose build`. Danach `docker compose up -d`. Caddy, PostgreSQL und LogLynx sind fremde Images und werden nicht von StaticHub veröffentlicht.

## Fehlersuche

| Symptom | Prüfen |
|---|---|
| Portal nicht erreichbar | `docker compose ps`, `docker compose logs --tail 100 django` |
| Deployment gibt 401 | Token der Domain prüfen, Token gelten nur für ihre Domain |
| Deployment gibt 507 | freier Platz unter `STATICHUB_RELEASE_ROOT` (`STATICHUB_MIN_FREE_BYTES`) |
| Website zeigt alten Stand | `manage.py reconcile_releases`, `verify_restore` (jeweils mit `docker compose exec django python`) |
| Review bleibt „Wartet“ | `docker compose logs --tail 100 review-worker` (Chromium ist im Image enthalten) |
| Mails kommen nicht an | Mail-Jobs im Tab „Funktionen“ ansehen: „Ausgang unklar“ nie blind wiederholen, erst im Mailserver nachsehen |
| Endpunkt antwortet 503 | Fehlercode in der Antwort: `secret_missing`, `secret_disabled`, `secret_unreadable`, `function_misconfigured` |
| Statistik fehlt | siehe [Statistik](statistik.md) |
| Caddy lädt nicht | `docker compose logs --tail 100 caddy` und `docker compose exec django python manage.py sync_caddy` (zeigt Validierungsfehler) |

!!! note "Nicht auf dem Zielserver geprüft"
    Image, Compose-Stack, Deployment, Reload von Caddy, Chromium im Worker, Backup und Restore (inklusive abweichendem Schlüssel) wurden lokal mit Docker getestet. Der Betrieb mit echten Domains und Zertifikaten auf dem Zielserver steht noch aus. LogLynx wurde lokal als Container mit echtem Caddy geprüft (siehe [Statistik](statistik.md)).
