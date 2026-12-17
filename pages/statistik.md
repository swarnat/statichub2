# Statistik (LogLynx)

Für jede Domain lässt sich eine Besucherstatistik einschalten. Dafür schreibt Caddy die Zugriffe der Domain in ein gemeinsames JSON-Access-Log, das [LogLynx](https://github.com/K0lin/loglynx) einliest. StaticHub zeigt die Zahlen im Portal unter **Statistik**. Die LogLynx-API selbst bleibt intern.

## Einschalten

Plattform-Admins schalten die Erfassung unter **Einstellungen** der Domain ein („Zugriffe für die Statistik erfassen“). Neue Domains starten **ausgeschaltet**.

- StaticHub erzeugt daraufhin die Caddy-Konfiguration neu, prüft sie (`caddy validate`) und lädt sie. Eine ungültige Konfiguration wird nie geschrieben, der laufende Stand bleibt.
- Ein normales Website-Deployment ändert die Caddy-Konfiguration nicht und braucht deshalb keinen Reload.
- Erfasst werden nur Zugriffe der Produktions-Domain, die **nach** dem Einschalten stattfinden. Admin-, API- und Draft-Hosts schreiben nie in das Log.
- Preview-Zugriffe laufen über die Draft-Domain und Screenshots des visuellen Reviews über einen internen Server. Beide kommen nie an der Produktions-Domain vorbei und verfälschen die Zahlen nicht.
- Im Log fehlen die Kopfzeilen `Authorization`, `Proxy-Authorization`, `Cookie` und `Set-Cookie`, denn LogLynx speichert Header unverändert.

Beim Ausschalten endet die Erfassung neuer Einträge. Bereits importierte Zahlen bleiben nach der Aufbewahrung von LogLynx erhalten.

## Wer sieht was

Mitglieder mit dem Recht **Statistik ansehen** (und Plattform-Admins) sehen den Tab **Statistik** ihrer Domain. Zeitraum wählbar: 24 Stunden, 7 oder 30 Tage.

- Django prüft das Recht vor **jeder** Abfrage, auch bevor der Cache gefragt wird.
- Der Hostname kommt aus der geprüften Domain, nie aus dem Browser. Der Browser kann nur den Zeitraum aus einer festen Liste wählen, aber keine Ziel-Hosts, API-Pfade oder Filter vorgeben.
- Der Cache (60 Sekunden, `STATICHUB_STATS_CACHE_SECONDS`) unterscheidet Domain und Zeitraum.
- Ist LogLynx nicht erreichbar, zeigt der Tab eine Meldung. Der Rest des Portals bleibt nutzbar.
- Die Funktionskonfiguration der Websites (Endpunkte, `http_read.v1`) hat keinen Zugang zu LogLynx.

Verwendete LogLynx-Abfragen: `stats/summary`, `stats/timeline`, `stats/top/paths`, jeweils gefiltert auf `service=<Hostname>` und `service_type=host`.

## Betrieb von LogLynx

LogLynx läuft als optionaler Container (`loglynx`, Compose-Profil `statistik`) und liest das Access-Log aus dem Volume `accesslog` (`CADDY_LOG_PATH`). Der Container veröffentlicht keinen Port, StaticHub erreicht ihn im internen Docker-Netz über `STATICHUB_LOGLYNX_URL` (`http://loglynx:8080/api/v1`). Start: `docker compose -f deploy/compose.yaml --env-file deploy/.env --profile statistik up -d`.

Caddy schreibt das Log in das Volume `accesslog`, LogLynx bindet es nur lesend ein. Eine Rotation (logrotate oder Caddy-eigene `roll_size`) ist nötig, damit das Log nicht unbegrenzt wächst. LogLynx beschreibt in seiner Dokumentation den Umgang mit Log-Rotation.

!!! warning "Aufbewahrung"
    Die Aufbewahrung der Statistik ist eine Einstellung von LogLynx und **unabhängig** von der dauerhaften Aufbewahrung der Revisionen. LogLynx löscht Einträge automatisch nach `DB_RETENTION_DAYS` (Standard **60 Tage**, `0` schaltet das Löschen ab und lässt die Datenbank unbegrenzt wachsen). Der Zeitpunkt der Bereinigung folgt `DB_CLEANUP_TIME` und `DB_CLEANUP_INTERVAL`. `deploy/compose.yaml` setzt 365 Tage (`DB_RETENTION_DAYS` am Dienst `loglynx`). Wähle den Wert nach Datenschutzvorgaben. Die Statistik-Ansicht von StaticHub bietet höchstens 30 Tage an.

## Lokal gegen eine echte LogLynx-Instanz prüfen

Der Test `tests/stats/test_loglynx_live.py` läuft nur mit einer echten Instanz (Docker genügt, nichts davon ist Produktion):

1. Caddy mit der erzeugten `log`-Konfiguration (siehe `deploy/caddy/Caddyfile.example`) ein paar Anfragen mit `Host: www.example.org` beantworten lassen. Das JSON-Log liegt in einem Verzeichnis.
2. LogLynx mit `k0lin/loglynx` starten: `CADDY_LOG_PATH=/logs/access.log`, `LOG_AUTO_DISCOVER=false`, `DB_PATH=/data/loglynx.db`, `GEOIP_ENABLED=false`, Port 8080 lokal, Verzeichnis des Logs nur lesend einhängen.
3. `STATICHUB_TEST_LOGLYNX_URL=http://127.0.0.1:8080/api/v1 uv run pytest tests/stats/test_loglynx_live.py`

Der Test prüft, dass die Zahlen genau zum angefragten Hostnamen gehören und eine Domain ohne Zugriffe leere Ergebnisse statt eines Fehlers liefert. LogLynx antwortet in diesem Fall mit `null` statt `[]`, was der Client als „keine Daten“ behandelt.

## Fehlersuche

| Symptom | Ursache und Abhilfe |
|---|---|
| Tab zeigt „abgeschaltet“ | Erfassung in den Einstellungen der Domain einschalten |
| Tab zeigt „nicht erreichbar“ | LogLynx läuft nicht oder `STATICHUB_LOGLYNX_URL` stimmt nicht: `docker compose ... ps loglynx` und `docker compose ... logs loglynx` |
| Keine neuen Zahlen | Log-Datei prüfen (`tail /var/log/statichub/access.log`), Leserechte von LogLynx, Caddy-Konfiguration mit `manage.py sync_caddy --print` ansehen |
| Zahlen erscheinen verzögert | LogLynx importiert zeitversetzt, dazu kommt der Cache von StaticHub (Standard 60 Sekunden) |
