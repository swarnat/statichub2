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

LogLynx läuft als eigener Dienst (`deploy/systemd/statichub-loglynx.service`) und liest `STATICHUB_ACCESS_LOG` (`CADDY_LOG_PATH` in `loglynx.env`). Der Listener bleibt auf `127.0.0.1`. Die Adresse der API steht in `STATICHUB_LOGLYNX_URL`.

Caddy läuft als eigener Benutzer und schreibt das Log. Der LogLynx-Benutzer braucht Leserechte auf `/var/log/statichub`. Eine Rotation (logrotate oder Caddy-eigene `roll_size`) ist nötig, damit das Log nicht unbegrenzt wächst. LogLynx beschreibt in seiner Dokumentation den Umgang mit Log-Rotation.

!!! warning "Aufbewahrung"
    Die Aufbewahrung der Statistik ist eine Einstellung von LogLynx und **unabhängig** von der dauerhaften Aufbewahrung der Revisionen. Sie ist in der LogLynx-Dokumentation beschrieben und muss auf der Ziel-VM festgelegt werden. Dieses Repository hat sie nicht gegen eine laufende LogLynx-Instanz geprüft.

## Fehlersuche

| Symptom | Ursache und Abhilfe |
|---|---|
| Tab zeigt „abgeschaltet“ | Erfassung in den Einstellungen der Domain einschalten |
| Tab zeigt „nicht erreichbar“ | LogLynx läuft nicht oder `STATICHUB_LOGLYNX_URL` stimmt nicht: `systemctl status statichub-loglynx` |
| Keine neuen Zahlen | Log-Datei prüfen (`tail /var/log/statichub/access.log`), Leserechte von LogLynx, Caddy-Konfiguration mit `manage.py sync_caddy --print` ansehen |
| Zahlen erscheinen verzögert | LogLynx importiert zeitversetzt, dazu kommt der Cache von StaticHub (Standard 60 Sekunden) |
