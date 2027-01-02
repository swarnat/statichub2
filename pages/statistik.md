# Statistik (LogLynx)

!!! note "Mit Auslieferungsknoten"
    Zugriffe über [Auslieferungsknoten](knoten.md) zählen mit. Sie treffen einige Sekunden später ein, nach einem Ausfall des Masters gesammelt. Siehe [Zugriffe der Knoten](#zugriffe-der-knoten).

Aktiviere in beiden Varianten zuerst das [Profil](setup.md#dienste-auswahlen) `statistik`. Ohne dieses Profil entfallen der Tab, die Einstellung und die Aufzeichnung für LogLynx. Die bisherige Auswahl pro Domain bleibt gespeichert.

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

Mitglieder mit dem Recht **Statistik ansehen** (und Plattform-Admins) sehen den Bereich **Statistik** ihrer Domain. Zeitraum wählbar: 24 Stunden, 7 oder 30 Tage oder ein [eigener Zeitraum](#eigener-zeitraum).

Der Bereich zeigt:

- **Zusammenfassung:** Anfragen, Besucher, Fehler, Erfolgsquote, Datenvolumen und Antwortzeit.
- **Anfragen im Verlauf:** ein Säulendiagramm, bei 24 Stunden je Stunde, bei 7 und 30 Tagen je Tag. Zeitabschnitte ohne Zugriffe erscheinen als leere Säule, damit der Verlauf nicht gestaucht wird. Die Zeiten sind in UTC. Fährt man mit der Maus über eine Säule, erscheint der genaue Wert. Der höchste Wert ist dunkel hervorgehoben und beschriftet. Unter „Verlauf als Tabelle“ stehen dieselben Werte als Text.
- **Länder:** Anfragen, Anteil und Besucher je Land, siehe [Länder](#lander).
- **Häufigste Seiten:** Adressen mit `/` am Ende, mit `.html` oder `.htm` oder ohne Dateiendung, nur erfolgreiche Aufrufe (Status 200).
- **Häufigste Dateien:** alle anderen Adressen, zum Beispiel Bilder, Stylesheets, Skripte, PDFs und `favicon.ico`, ebenfalls nur Status 200.
- **404-Fehler:** die häufigsten Adressen, die nicht gefunden wurden, Seiten und Dateien zusammen.
- **Serverfehler:** die häufigsten Adressen mit einem Status von 500 bis 599, mit dem genauen Statuscode. Dieselbe Adresse kann mit verschiedenen Codes mehrfach erscheinen.

Jede Liste zeigt höchstens zehn Einträge. LogLynx unterscheidet Seiten und Dateien nicht. StaticHub holt deshalb die 500 häufigsten Pfade mit Status 200 und teilt sie selbst auf.

!!! note "Status 304 zählt nicht mit"
    Fragt ein Browser eine bereits geladene Seite erneut an und hat sie sich nicht geändert, antwortet Caddy mit 304 (Nicht geändert). Diese Aufrufe fehlen in „Häufigste Seiten“ und „Häufigste Dateien“, sind aber in der Zusammenfassung und im Diagramm enthalten.

### Eigener Zeitraum

Unter **Von** und **Bis** wählst du zwei Tage der letzten 365 Tage. Beide zählen vollständig mit, in UTC. Das Diagramm zeigt einen einzelnen Tag je Stunde, bis zu 90 Tage je Tag und längere Zeiträume je Monat.

LogLynx liefert für eigene Zeiträume höchstens 50 Adressen und kennt dort keinen Statusfilter. „Häufigste Seiten“ und „Häufigste Dateien“ enthalten deshalb auch Aufrufe mit Fehlern. Die Listen „404-Fehler“ und „Serverfehler“ fehlen. Bei sehr vielen Zugriffen kann die Auswertung einige Sekunden dauern.

### Länder

LogLynx ordnet jede IP-Adresse über eine Länderdatenbank einem Land zu. Der Compose-Stack lädt dafür die freie Datenbank von [DB-IP](https://db-ip.com) ohne Konto. Die Zuordnung ist eine Schätzung, etwa bei VPN-Zugängen und Mobilfunk. Nicht erkannte Adressen stehen unter „Nicht zugeordnet“.

- **Nur neue Zugriffe:** Zugriffe von vor der Einrichtung erhalten nachträglich kein Land.
- **Download:** Der Dienst `geoip` läuft bei jedem `docker compose up -d` vor LogLynx und ersetzt eine fehlende oder über 30 Tage alte Datei. Der Server ruft dafür `download.db-ip.com` auf. Daten über Besucher werden nicht übertragen.
- **Aktualisieren:** `docker compose up -d` und danach `docker compose restart loglynx`, denn LogLynx liest die Datei nur beim Start. Einmal im Quartal genügt.
- **Kein Download möglich:** LogLynx startet trotzdem. Es fehlt nur die Auswertung nach Ländern. Die Ursache zeigt `docker compose logs geoip`.

### CI und eigene Besuche ausnehmen

Zugriffe auf Portal, Deploy-API und Vorschauadressen zählen nie mit. Auf der Live-Website selbst lässt Caddy außerdem diese Zugriffe weg:

- **Werkzeuge:** Aufrufe, deren Browserkennung mit einem bekannten Werkzeug beginnt, zum Beispiel `curl`, `wget`, `python-requests`, `node` oder `Playwright`. Ebenso ferngesteuerte Browser wie `HeadlessChrome`, Lighthouse, Cypress und Puppeteer. Meldet sich ein CI-Test mit einer gewöhnlichen Browserkennung, zählt er mit. Setze dort eine eigene Kennung, zum Beispiel `curl/ci`.
- **Eigener Browser:** Klicke unten im Bereich **Statistik** auf **Diesen Browser nicht zählen**. Die Website setzt dann ein Cookie, das bis zu 400 Tage gilt. Das ist je Domain und je Browser einmal nötig, auch nach dem Löschen der Cookies und im privaten Fenster. **Wieder zählen** hebt es auf.

Beides wirkt auf dem Master und auf [Knoten](knoten.md), aber nicht rückwirkend. Bei [passwortgeschützten Websites](portal.md#live-website-mit-passwort-schutzen) zählen auch abgewiesene Anmeldungen nicht mit.

### LogLynx mit Statusfilter

Die Statuslisten brauchen eine Erweiterung von LogLynx: Der Endpunkt `stats/top/paths` versteht dort die Parameter `status` (zum Beispiel `200`, `404` oder `5xx`) und `by_status=true` (eine Zeile je Pfad und Statuscode, mit `status_code`). Das Original-Image `k0lin/loglynx` kennt diese Parameter noch nicht und ignoriert sie. Der Compose-Stack nutzt deshalb standardmäßig das Image `swarnat/loglynx:latest`. Ein anderes Image lässt sich über `STATICHUB_LOGLYNX_IMAGE` in `.env` setzen.

Läuft ein LogLynx ohne Statusfilter, erkennt StaticHub das an den fehlenden Statuscodes in der Antwort. Der Bereich zeigt dann Seiten und Dateien wie früher mit allen Aufrufen, blendet die Listen „404-Fehler“ und „Serverfehler“ aus und weist darauf hin. Falsche Zahlen entstehen nicht.

- Django prüft das Recht vor **jeder** Abfrage, auch bevor der Cache gefragt wird.
- Der Hostname kommt aus der geprüften Domain, nie aus dem Browser. Der Browser kann nur den Zeitraum wählen, aber keine Ziel-Hosts, API-Pfade oder Filter vorgeben.
- Der Cache (60 Sekunden, `STATICHUB_STATS_CACHE_SECONDS`) unterscheidet Domain und Zeitraum.
- Ist LogLynx nicht erreichbar, zeigt der Tab eine Meldung. Der Rest des Portals bleibt nutzbar.
- Die Funktionskonfiguration der Websites (Endpunkte, `http_read.v1`) hat keinen Zugang zu LogLynx.

Verwendete LogLynx-Abfragen: `stats/summary`, `stats/timeline`, `stats/top/paths` (dreimal mit `by_status=true`: `status=200` und `limit=500`, `status=404` und `status=5xx` mit `limit=10`), `stats/top/countries` und für eigene Zeiträume `stats/compare`, jeweils gefiltert auf `service=<Hostname>` und `service_type=host`.

## Betrieb von LogLynx

LogLynx läuft als optionaler Container (`loglynx`, Compose-Profil `statistik`) und liest das Access-Log aus dem Volume `accesslog` (`CADDY_LOG_PATH`). Der Container veröffentlicht keinen Port, StaticHub erreicht ihn im internen Docker-Netz über `STATICHUB_LOGLYNX_URL` (`http://loglynx:8080/api/v1`). Start im Installationsverzeichnis mit `docker compose up -d`.

Caddy schreibt das Log in das Volume `accesslog`, LogLynx bindet es nur lesend ein. Eine Rotation (logrotate oder Caddy-eigene `roll_size`) ist nötig, damit das Log nicht unbegrenzt wächst. LogLynx beschreibt in seiner Dokumentation den Umgang mit Log-Rotation.

`BATCH_SIZE` steht in `docker-compose.yml` auf 10.000. Beim Standardwert 1.000 überspringt LogLynx Zeilen, wenn viele auf einmal eintreffen. Nach einem Neustart von LogLynx fehlt jeweils der erste neue Zugriff, das ist ein Fehler in LogLynx.

!!! warning "LogLynx zählt einzelne Zugriffe auf den Master nicht"
    Die geprüfte Version von `swarnat/loglynx` lässt bei jedem Einlesen die erste neue Zeile aus. Kommen Zugriffe einzeln, fehlt in einem Test jeder zweite. Betroffen ist das Log des Masters. Zugriffe über Knoten sind durch eine Leerzeile vor jedem Block geschützt. Beheben lässt sich das nur in LogLynx selbst.

### Zugriffe der Knoten

Knoten zeichnen nur Domains mit eingeschalteter Statistik auf und übertragen neue Zugriffe alle paar Sekunden an den Master. Übertragen werden nur die Angaben, die LogLynx auswertet, darunter IP-Adresse, Adresse der Seite, Browserkennung und Herkunftsseite. Cookies und Zugangsdaten gelangen nicht ins Log.

- **Auf dem Master** liegen die Zugriffe in `/var/log/statichub/nodes.log`, neben dem Log von Caddy. Ab 50 MB beginnt eine neue Datei, die vorherige bleibt als `nodes.log.1` liegen. Steht LogLynx länger still, können Zugriffe aus einer bereits ersetzten Datei fehlen.
- **Fällt der Master aus**, sammelt der Knoten weiter und überträgt nach dessen Rückkehr. Wiederholte Übertragungen erkennt LogLynx und zählt sie nur einmal.
- **Auf dem Knoten** wechselt das Log täglich oder ab 50 MB. Höchstens 14 ältere Dateien bleiben bis zu 14 Tage liegen. Aufgeräumt wird beim nächsten Wechsel, also nur solange Zugriffe eintreffen.
- **Beim ersten Mal** kann es bis zu fünf Minuten dauern, bis LogLynx die neue Datei entdeckt.

!!! warning "Aufbewahrung"
    Die Aufbewahrung der Statistik ist eine Einstellung von LogLynx und **unabhängig** von der dauerhaften Aufbewahrung der Revisionen. LogLynx löscht Einträge automatisch nach `DB_RETENTION_DAYS` (Standard **60 Tage**, `0` schaltet das Löschen ab und lässt die Datenbank unbegrenzt wachsen). Der Zeitpunkt der Bereinigung folgt `DB_CLEANUP_TIME` und `DB_CLEANUP_INTERVAL`. `docker-compose.yml` setzt 365 Tage (`DB_RETENTION_DAYS` am Dienst `loglynx`). Wähle den Wert nach Datenschutzvorgaben. Die Statistik-Ansicht von StaticHub bietet höchstens 365 Tage an.

## Lokal gegen eine echte LogLynx-Instanz prüfen

Der Test `tests/stats/test_loglynx_live.py` läuft nur mit einer echten Instanz (Docker genügt, nichts davon ist Produktion):

1. Caddy mit der erzeugten `log`-Konfiguration (siehe `deploy/caddy/Caddyfile.example`) ein paar Anfragen mit `Host: www.example.org` beantworten lassen. Das JSON-Log liegt in einem Verzeichnis.
2. LogLynx mit `swarnat/loglynx` (oder `k0lin/loglynx` für das Verhalten ohne Statusfilter) starten: `CADDY_LOG_PATH=/logs/access.log`, `LOG_AUTO_DISCOVER=false`, `DB_PATH=/data/loglynx.db`, `GEOIP_ENABLED=false` (oder eine Länderdatenbank über `GEOIP_COUNTRY_DB`), Port 8080 lokal, Verzeichnis des Logs nur lesend einhängen.
3. `STATICHUB_TEST_LOGLYNX_URL=http://127.0.0.1:8080/api/v1 uv run pytest tests/stats/test_loglynx_live.py`. Mit `STATICHUB_TEST_LOGLYNX_STATUS=1` prüft der Test zusätzlich, dass der Statusfilter erkannt wird, mit `STATICHUB_TEST_LOGLYNX_GEOIP=1` die Länder.

Der Test prüft, dass die Zahlen genau zum angefragten Hostnamen gehören und eine Domain ohne Zugriffe leere Ergebnisse statt eines Fehlers liefert. LogLynx antwortet in diesem Fall mit `null` statt `[]`, was der Client als „keine Daten“ behandelt.

## Fehlersuche

| Symptom | Ursache und Abhilfe |
|---|---|
| Tab zeigt „abgeschaltet“ | Erfassung in den Einstellungen der Domain einschalten |
| Tab zeigt „nicht erreichbar“ | LogLynx läuft nicht oder `STATICHUB_LOGLYNX_URL` stimmt nicht: `docker compose ... ps loglynx` und `docker compose ... logs loglynx` |
| Keine neuen Zahlen | Log-Datei prüfen (`tail /var/log/statichub/access.log`), Leserechte von LogLynx, Caddy-Konfiguration mit `manage.py sync_caddy --print` ansehen |
| Hinweis „brauchen eine LogLynx-Version mit Statusfilter“ | Das laufende Image kennt `status` nicht: `docker compose ... ps loglynx` zeigt das Image. `STATICHUB_LOGLYNX_IMAGE` prüfen, dann `docker compose pull loglynx` und `docker compose up -d loglynx` |
| Zugriffe über Knoten fehlen | Auf dem Knoten `docker compose logs agent` nach „Zugriffe nicht übertragen“ durchsuchen. Auf dem Master mit `docker compose exec django tail -n 2 /var/log/statichub/nodes.log` prüfen, ob etwas ankommt. Beide Compose-Dateien müssen [aktuell sein](knoten.md#betrieb) |
| „Für diesen Zeitraum ist kein Land erfasst“ | Es gab noch keine Zugriffe seit der Einrichtung der [Länder](#lander), oder der Download schlug fehl: `docker compose logs geoip`. Ältere Compose-Dateien kennen den Dienst nicht und müssen ersetzt werden |
| Zahlen erscheinen verzögert | LogLynx importiert zeitversetzt, dazu kommt der Cache von StaticHub (Standard 60 Sekunden) |
