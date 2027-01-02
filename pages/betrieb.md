# Betrieb

Die Tabelle beschreibt den Standard mit allen Profilen. [Slim](setup.md) verwendet nur `postgres`, `django` und `caddy`, optional auch `loglynx`. Für Upload- und Worker-Logs in Slim nutze `docker compose logs --tail 100 django`. Ein Neustart von `django` betrifft dort auch laufende Uploads und Hintergrundarbeit. Die Backup- und Restore-Befehle gelten für beide Varianten.

Alle Dienste laufen als Docker-Container auf einer VM (2 vCPU, 8 GB RAM), verwaltet mit Docker Compose. Die Einrichtung steht unter [Setup](setup.md). Führe die Compose-Befehle im Installationsverzeichnis neben `docker-compose.yml` und `.env` aus.

| Container | Aufgabe |
|---|---|
| `postgres` | Datenbank |
| `caddy` | TLS, statische Dateien, Reverse Proxy, einziger Dienst mit veröffentlichten Ports |
| `django` | Portal, interne Endpunkte (gunicorn) |
| `review-worker` | Vergleich und Speicherung der Ergebnisse |
| `browser` | Chromium ohne Netzwerk oder Anwendungssecrets |
| `deploy-api` | Empfang der Archive und Statusabfragen |
| `deployment-worker` | Entpacken, Analyse, Veröffentlichung und zeitgesteuerte Datenabrufe |
| `function-worker` | E-Mail-Zustellung |
| `editor-worker` | optional, verarbeitet Git- und KI-Aufträge, Uploads und Browservergleiche für den [KI-Editor](editor.md) (Profil `editor`) |
| `editor-runner` | optional, bearbeitet die übergebenen Website-Quellen im Arbeitsspeicher ohne Netzwerk (Profil `editor`) |
| `editor-hugo` | optional, baut Hugo-Websites für Seitenliste und Browserprüfung (Profil `editor`) |
| `hugo` | optional, baut hochgeladene [Hugo-Projekte](hugo.md) ohne Netzwerk (Profil `hugo`) |
| `hugo-worker` | optional, verarbeitet Uploads, Datenabrufe und den täglichen Neubau dieser Projekte (Profil `hugo`) |
| `purge` | löscht täglich alte Funktionsprotokolle und erledigte Mail-Jobs |
| `geoip` | optional, lädt vor LogLynx die [Länderdatenbank](statistik.md#lander) und beendet sich (Profil `statistik`) |
| `loglynx` | optional, liest das Access-Log, interne Statistik-API (Profil `statistik`) |

Außer Caddy veröffentlicht kein Container einen Port. Browser, Hugo-Dienst und Editor-Runner sind vom Netzwerk getrennt. Die übrigen Dienste erreichen sich im internen Docker-Netz. LogLynx hat ein eigenes Netz ohne Internetzugang und erreicht darin nur Django. Die Steuerung von Caddy läuft über einen Socket, den nur `django` und `caddy` teilen. Kein Dienst kann zusätzliche Systemrechte erlangen, und nur `postgres` bekommt das Passwort des Datenbank-Administrators. Caddy liest die Release-Dateien nur lesend, Django und die Deployment-Dienste verwalten die Schreibzugriffe. Der Deployment-Worker nimmt nach einem Abbruch den ältesten offenen Auftrag wieder auf. Bricht derselbe Auftrag dreimal ab, zum Beispiel aus Speichermangel, gilt er als fehlgeschlagen und der nächste ist an der Reihe. Reste abgebrochener Uploads löscht er nach einem Tag. Vor einer Wiederherstellung die Uploads pausieren und die Warteschlange leeren.

## Neustart

| Was | Befehl | Wirkung |
|---|---|---|
| Neues Website-Deployment | nichts | Der Live-Zeiger wechselt atomar, kein Reload |
| Domainliste, Statistik-Schalter oder Passwortschutz geändert | automatisch (`STATICHUB_CADDY_AUTO_SYNC`) oder `docker compose exec django python manage.py sync_caddy` | Konfiguration wird validiert, erst dann geladen |
| Django neu starten | `docker compose restart django` | laufende Requests werden im Rahmen des Timeouts abgeschlossen |
| Worker neu starten | `docker compose restart review-worker function-worker` | Der laufende Job wird zuerst fertig. Docker wartet darauf bis zu 5 Minuten, bei Uploads und E-Mails eine Minute. Hängende Review-Jobs werden neu eingereiht, hängende Mail-Jobs als „Ausgang unklar“ markiert |
| Nach Anwendungsupdate | `docker compose pull django && docker compose up -d` | Migrationen laufen beim Start von `django` |
| Nach einem Absturz | `docker compose exec django python manage.py reconcile_releases` | gleicht Datenbank und Live-Zeiger an |
| Anmeldung nach Fehlversuchen gesperrt | `docker compose exec django python manage.py unlock_logins` | hebt die [Pause von 15 Minuten](portal.md#anmeldung-und-sichtbarkeit) für alle auf |

Die Container starten nach einem Neustart der VM von selbst (`restart: unless-stopped`). Die Reihenfolge regeln die Abhängigkeiten: PostgreSQL, Django, Worker und Caddy.

## Logs und Speicherplatz

Docker behält je Container höchstens 50 MB Log (fünf Dateien mit 10 MB). Ältere Zeilen entfallen, ebenso das Log eines Containers, den ein Update neu erstellt. Brauchst du Logs länger, leite sie an ein eigenes System weiter. Der Docker-Dienst kann dafür auf einen anderen Logtreiber eingestellt sein. Die Compose-Dateien setzen trotzdem `json-file`, passe dann den Abschnitt `x-logging` an.

## Image-Version

Bei einem Merge in `main` veröffentlicht GitHub Actions `swarnat/statichub:latest` auf Docker Hub. Für Git-Tags gibt es gleichnamige Image-Tags. Wenn du eine feste Version verwenden möchtest, ersetze `latest` unter `x-app` in `docker-compose.yml` durch den veröffentlichten Tag.

Prüfe vor dem Update die [Pflichtangaben für Passwörter und Schlüssel](setup.md#pflichtangaben-fur-passworter-und-schlussel). Standard und Slim brechen den Start bei ungültigen Angaben ab. Eine Änderung der `.env` allein ändert die Passwörter in einem bestehenden PostgreSQL-Volume nicht. Stimme Änderungen mit den Datenbankrollen ab. Bewahre den bisherigen Fernet-Schlüssel für bestehende Daten auf. Ein Wechsel des Django-Signaturschlüssels kann Sitzungen ungültig machen.

Der Wechsel von Django 5.2 auf 6.1 ist ein Hauptversionsupdate. Das mitgelieferte
PostgreSQL 16 kann unverändert bleiben (Django 6.1 benötigt mindestens PostgreSQL 15).
Vor dem Update ein [Backup](#backup-und-restore) erstellen und die bisherige
Image-Version für eine Rückkehr bereithalten. Prüfe danach zuerst die
Migrationen, Anmeldung, ein Deployment im Freigabemodus und den KI-Editor
auf einer Testinstanz. Die Projektversion 6.1 hat einen kürzeren Supportzeitraum
als 5.2 LTS; plane daher rechtzeitig den nächsten unterstützten Django-Stand.

## Backup und Restore

Für Backup und Restore benötigst du zusätzlich die beiden Hilfsskripte. Lade sie einmalig im Installationsverzeichnis herunter, auch auf einem neuen Server vor einem Restore.

```bash
quelle=https://raw.githubusercontent.com/swarnat/statichub2/main/deploy
curl -fsSL "$quelle/backup.sh" -o backup.sh
curl -fsSL "$quelle/restore.sh" -o restore.sh
chmod 700 backup.sh restore.sh
```

Die PostgreSQL-Sicherung enthält auch die privaten Auftragsentwürfe und deren Medien. Berücksichtige diese Daten beim Speicherbedarf und schütze die Sicherungen vor unberechtigtem Zugriff. Eine Löschung im Portal ändert bestehende Sicherungen nicht.

Gesichert werden drei Dinge: die PostgreSQL-Datenbank, das Volume `releases` und der **Anwendungsschlüssel** (die Datei `.env` mit `DJANGO_SECRET_KEY` und `STATICHUB_SECRETS_KEY`).

```bash
./backup.sh /backup/statichub
```

Es entstehen `db-<Zeit>.dump`, `releases-<Zeit>.tar`, `keys-<Zeit>.env` und eine Prüfsummendatei. **Bewahre `keys-*.env` getrennt von den anderen Dateien auf** (zum Beispiel verschlüsselt an einem anderen Ort), sonst liegt der Schlüssel neben den verschlüsselten Secrets. Ohne den passenden Schlüssel sind alle Secrets nach einem Restore unbrauchbar. Das gilt auch für Formulareingaben, die noch auf [Auslieferungsknoten](knoten.md#formulare-bei-einem-ausfall) warten.

Die Datenbank wird vor den Dateien gesichert. Artefakte sind unveränderlich und kommen nur hinzu, die Dateien enthalten also mindestens alles, worauf die Datenbank zeigt. Die Zertifikate von Caddy (Volume `caddy-data`) gehören nicht zum Backup: Caddy holt sie nach einem Restore neu.

### Restore

1. Dienste stoppen: `docker compose down`. Die Volumes bleiben erhalten. Auf einem neuen Server startest du mit leeren Volumes.
2. `keys-<Zeit>.env` als `.env` zurückspielen.
3. ```bash
   ./restore.sh /backup/statichub <Zeit>
   ```
   Das Skript prüft die Prüfsummen und dass `.env` zum Backup passt, startet nur PostgreSQL, ersetzt die Datenbank in einem Schritt, spielt die Dateien zurück, führt die Migrationen und die Übernahme älterer globaler Artefakte pro Domain aus, gleicht Live-Zeiger an (`reconcile_releases`) und prüft den Zusammenhang. Scheitert das Ersetzen der Datenbank, bleibt ihr bisheriger Inhalt erhalten.

    Das klappt auch nach einem missglückten Update, wenn die Datenbank schon Tabellen der neueren Version enthält. Trage vorher wieder die Image-Version ein, zu der das Backup gehört, und verwende die damalige Compose-Datei.
4. Dienste starten: `docker compose up -d`.

### Restore prüfen

`docker compose exec django python manage.py verify_restore` ändert nichts und prüft:

- Jede Revision verweist auf das Artefakt ihrer Domain. Die Prüfung liest die Dateien jedes unterschiedlichen Webroots und vergleicht den SHA-256-Gesamthash mit der Revision. Bei großen Beständen dafür Zeit und I/O einplanen.
- Für [Template-Revisionen](templates.md) prüfen `verify_restore` und `scope_artifacts` das Originalarchiv im Volume `releases` und die öffentliche Ausgabe. Sie entpacken eine private Kopie unter den aktuellen Upload- und Entpackgrenzen und vergleichen die SHA-256-Werte von Archiv, Eingabebaum, Manifest und `_data/site.json` mit der Revision. Der Renderer läuft dabei nicht. Plane dafür zusätzlichen Speicher ein. Schütze das Backup wie die privaten Quellen.
- Bei [Hugo-Projekten](hugo.md#aufbewahrung) gilt dasselbe. Planmäßig entfernte Originalarchive sind vermerkt und gelten nicht als Fehler. Jedes Archiv wird nur einmal entpackt, auch wenn viele Revisionen daraus entstanden sind.
- Bei [Datenquellen](datenquellen.md) liegen Zeitplan, Quelldefinitionen und Datenstände in PostgreSQL. Die Wiederherstellungsprüfung vergleicht auch den Hash der aufbereiteten Daten. Pausiere Quellen vor der Sicherung für einen Umzug, damit die wiederhergestellte Instanz keine Abrufe startet.
- Jeder Live-Zeiger zeigt auf die Revision, die die Datenbank als live führt, und auf ein vorhandenes Artefakt.
- Alle Secrets einschließlich der SMTP-Verbindungsdaten, der Git-Tokens und API-Schlüssel des KI-Editors lassen sich mit dem vorhandenen Schlüssel entschlüsseln (ohne Wertausgabe).

Das Ergebnis ist ein Exit-Code ungleich 0 bei Problemen. Führe die Prüfung nach jedem Restore und regelmäßig im Betrieb aus.

Bei [Wildcard-TLS über DNS-01](caddy.md#wildcard-uber-dns-01-aktivieren) das Override und `caddy-dns.token` mit allen Zugangsdaten separat und geschützt sichern. Den Modulcache kann Compose neu aufbauen.

## Fehlersuche

Alle Dienste schreiben Fehler in das Docker-Log. Die Zeile nennt Auftrag, Meldung, technische Ursache und Codestelle. Verarbeitungsfehler lassen Eingaben, Secrets und Texte fremder Bibliotheken aus. Serverfehler des Portals erscheinen mit Traceback, der auch Eingaben enthalten kann. Behandle Logs deshalb vertraulich. Einen Überblick gibt `docker compose logs --since 1h | grep -E 'ERROR|WARNING'`.

| Symptom | Prüfen |
|---|---|
| Portal nicht erreichbar | `docker compose ps`, `docker compose logs --tail 100 django` |
| Deployment gibt 401 | Token der Domain prüfen, Token gelten nur für ihre Domain |
| Deployment gibt 507 | freier Platz unter `STATICHUB_RELEASE_ROOT` (`STATICHUB_MIN_FREE_BYTES`) |
| Website zeigt alten Stand | `manage.py reconcile_releases`, `verify_restore` (jeweils mit `docker compose exec django python`) |
| Review bleibt „Wartet“ | `docker compose logs --tail 100 review-worker` (Chromium ist im Image enthalten) |
| Mails kommen nicht an | Mail-Jobs im Bereich „Funktionen“ ansehen: „Ausgang unklar“ nie blind wiederholen, erst im Mailserver nachsehen |
| Endpunkt antwortet 503 | Fehlercode in der Antwort: `secret_missing`, `secret_disabled`, `secret_unreadable`, `function_misconfigured` |
| Portal meldet „Caddy hat sie aber nicht übernommen“ | `docker compose logs --tail 50 django` zeigt die Ursache. Läuft Caddy, mit `docker compose exec django python manage.py sync_caddy` erneut laden |
| Statistik fehlt | siehe [Statistik](statistik.md) |
| Vorschau meldet `ERR_SSL_PROTOCOL_ERROR` | Caddy hat kein Zertifikat bestellt. `docker compose logs --tail 100 caddy` nach `ask` durchsuchen. Bei Status 400 oder 301 Image aktualisieren, bei 403 `STATICHUB_INTERNAL_TOKEN` prüfen und Django sowie Caddy neu erstellen, bei 404 ist die Adresse keiner Domain zugeordnet |
| Browser warnt vor dem Zertifikat einer Website | Steht im Kopf der Domain **Zertifikat aus**, unter **Einstellungen** die [Anforderung wieder einschalten](caddy.md#website-vor-der-dns-umstellung-aufbauen). Sonst DNS-Eintrag und `docker compose logs --tail 100 caddy` prüfen |
| Caddy lädt nicht | `docker compose logs --tail 100 caddy` und `docker compose exec django python manage.py sync_caddy` (zeigt Validierungsfehler) |

!!! note "Nicht auf dem Zielserver geprüft"
    Image, Compose-Stack, Deployment, Reload von Caddy, Chromium im Worker, Backup und Restore (inklusive abweichendem Schlüssel) wurden lokal mit Docker getestet. Der Betrieb mit echten Domains und Zertifikaten auf dem Zielserver steht noch aus. LogLynx wurde lokal als Container mit echtem Caddy geprüft (siehe [Statistik](statistik.md)).
