# Auslieferungsknoten

Mit Auslieferungsknoten liefern mehrere Server deine veröffentlichten Websites aus. Fällt ein Knoten oder der Master aus, bleiben die Websites über die übrigen Server erreichbar. Knoten sind optional. Ohne sie ändert sich nichts.

Der **Master** ist deine bestehende StaticHub-Installation. Dort bleiben Portal, API, Vorschau, Datenbank und Worker. Die **Knoten** holen sich alle fünf Sekunden Änderungen ab und liefern von ihrer eigenen Platte aus.

| Fällt aus | Websites | Formulare und `/api/*` | Portal, Deployments, Vorschau |
|---|---|---|---|
| ein Knoten | über die übrigen Server erreichbar | funktionieren | funktionieren |
| der Master | über die Knoten erreichbar | E-Mail-Formulare nehmen Eingaben an und stellen sie später zu, alles andere antwortet mit 503 | nicht erreichbar |

Neue Stände erscheinen auf den Knoten um einige Sekunden versetzt. Entwürfe, Secrets und Zugangsdaten zur Datenbank gelangen nie auf einen Knoten.

## Voraussetzungen

- Ein eingerichtetes VPN zwischen Master und Knoten, zum Beispiel WireGuard auf den Hosts. Jeder Knoten erreicht den Master, untereinander brauchen die Knoten keine Verbindung.
- Je Knoten ein Server mit Docker, öffentlich erreichbaren Ports 80 und 443 und Platz für den Live-Stand und den jeweils vorherigen Stand aller Websites.
- Auf dem Master im VPN erreichbar: Port 80 für die Zertifikatsprüfung und Port 8090 für den Abgleich.

Port 8090 wird nur auf der VPN-Adresse geöffnet. Der Verkehr darüber ist durch das VPN verschlüsselt, nicht zusätzlich durch TLS. Trage deshalb nie eine öffentliche Adresse ein.

## Master vorbereiten

Lade im Installationsverzeichnis des Masters die Zusatzdatei neben `docker-compose.yml`.

```bash
curl -fsSL https://raw.githubusercontent.com/swarnat/statichub2/main/deploy/compose.nodes.yaml -o compose.nodes.yaml
```

Ergänze in `.env` die VPN-Adresse des Masters. Mit dem [DNS-Override](caddy.md#wildcard-uber-dns-01-aktivieren) lautet `COMPOSE_FILE` stattdessen `docker-compose.yml:docker-compose.override.yml:compose.nodes.yaml`.

```dotenv
COMPOSE_FILE=docker-compose.yml:compose.nodes.yaml
STATICHUB_NODE_BIND=10.8.0.1
```

```bash
docker compose pull
docker compose up -d
docker compose ps
```

`node-sync` sollte laufen. Das VPN muss vor Docker starten, sonst kann Caddy Port 8090 nach einem Neustart des Servers nicht öffnen. Bei WireGuard mit `wg-quick` hilft eine Abhängigkeit des Docker-Dienstes von `wg-quick@wg0.service`.

## Knoten einrichten

1. Öffne im Portal in der Domainliste **Knoten**, vergib einen Namen und kopiere das Token. Jeder Knoten bekommt ein eigenes.
2. Richte auf dem neuen Server ein Verzeichnis ein.

    ```bash
    mkdir -m 700 statichub-node && cd statichub-node
    umask 077
    quelle=https://raw.githubusercontent.com/swarnat/statichub2/main/deploy
    curl -fsSL "$quelle/compose.node.yaml" -o docker-compose.yml
    curl -fsSL "$quelle/node.env.example" -o .env
    ```

3. Trage in `.env` bei `STATICHUB_MASTER` die VPN-Adresse des Masters und bei `STATICHUB_NODE_TOKEN` das Token ein.
4. Starte den Knoten. Caddy startet erst nach dem ersten Abgleich, der je nach Datenmenge einige Minuten dauert.

    ```bash
    docker compose up -d
    docker compose logs -f agent
    ```

5. Im Portal steht der Knoten danach auf **aktuell**. Prüfe eine Website über genau diesen Knoten, bevor du den DNS-Eintrag änderst.

    ```bash
    curl -I --resolve www.example.org:443:<öffentliche-IP-des-Knotens> https://www.example.org/
    ```

6. Ergänze erst jetzt die Adresse des Knotens im DNS der Produktionsdomains. Admin-, API- und Vorschau-Hosts zeigen weiterhin nur auf den Master.

## DNS und Umschaltung

StaticHub schaltet DNS-Einträge nicht selbst um.

- **Mehrere `A`/`AAAA`-Einträge** je Domain verteilen die Zugriffe. Browser weichen meist auf eine andere Adresse aus, bei einem nicht antwortenden Server aber erst nach einer Wartezeit.
- **DNS mit Health-Check oder ein TCP-Load-Balancer** nimmt einen ausgefallenen Knoten aus der Verteilung. Prüfadresse auf Master und Knoten: `http://<IP-des-Servers>/.well-known/statichub-node`, erwartet wird Status 200. Rufe sie über die IP-Adresse ab. Mit dem Namen einer Website als Host leitet der Server auf HTTPS weiter.

Die Prüfadresse zeigt, dass Caddy auf dem Server antwortet. Ob eine bestimmte Website dort vollständig ist, zeigt sie nicht.

Der Master kann zusätzlich selbst Websites ausliefern, wenn seine Adresse mit im DNS steht.

## Passwortschutz

Schützt du eine [Live-Website mit Passwort](portal.md#live-website-mit-passwort-schutzen), fragt auch jeder Knoten danach. Er übernimmt die Einstellung beim nächsten Abgleich und prüft sie auch ohne Master. Ist ein Knoten vom Master getrennt oder noch nicht aktualisiert, liefert er die Website bis dahin **ohne Anmeldung** aus. Prüfe deshalb unter **Knoten**, dass alle auf dem aktuellen Stand sind.

## Zertifikate

Nur der Master bestellt Zertifikate für Produktionsdomains. Trifft die Prüfung von Let's Encrypt einen Knoten, leitet er sie über das VPN an den Master weiter. Danach übernehmen die Knoten Zertifikat und Schlüssel. Port 80 muss deshalb auf allen Servern im DNS der Domain offen sein.

Fällt der Master aus, gelten vorhandene Zertifikate weiter. Erneuerungen holt er nach seiner Rückkehr nach. Bleibt er wochenlang aus, laufen Zertifikate ab.

Zeigt eine Domain noch auf einen anderen Server, schalte die [Anforderung des Zertifikats](caddy.md#website-vor-der-dns-umstellung-aufbauen) aus. Ein selbst ausgestelltes Zertifikat gelangt nicht auf die Knoten. Bis ein gültiges vorliegt, liefern sie die Domain nicht über HTTPS aus.

Auf jedem Knoten liegen die privaten Schlüssel aller Produktionsdomains. Schütze die Knoten wie den Master.

## Formulare bei einem Ausfall

Solange der Master antwortet, reicht der Knoten jeden Aufruf direkt weiter und speichert nichts. Antwortet er nicht, nimmt der Knoten Eingaben für `send_mail.v1` selbst an. Besucher sehen dann wie gewohnt die Dankeseite. Ist der Master zurück, übergibt der Knoten die Eingaben nach wenigen Sekunden, und die E-Mails gehen raus.

- **Prüfungen:** Es gelten dieselben Regeln wie auf dem Master: Herkunft, Größe, Pflichtfelder und Rate-Limit (IPv6 je /64-Netz). Das Limit zählt jeder Knoten für sich.
- **Kein Doppelversand:** Jede Eingabe erhält vor dem ersten Versuch eine Kennung. Hatte der Master sie schon angenommen und nur die Antwort ging verloren, erkennt er die Wiederholung.
- **Verschlüsselung:** Eingaben liegen verschlüsselt auf dem Knoten. Entschlüsseln kann sie nur der Master mit `STATICHUB_SECRETS_KEY`. Fehlt dort ein gültiger Schlüssel, puffern die Knoten nichts. Wechselst du ihn, sind noch wartende Eingaben nicht mehr lesbar.
- **Grenzen:** höchstens 10.000 Eingaben oder 256 MiB je Knoten, 2.000 je Website. Danach antwortet das Formular mit 503. Nach 14 Tagen ohne Zustellung löscht der Knoten eine Eingabe und meldet das im Log.
- **Abgelehnte Eingaben:** Kann der Master eine Eingabe nicht übernehmen, etwa weil es das Formular nicht mehr gibt, steht sie im Portal der Domain unter **Funktionen → E-Mail-Zustellung** mit Grund und, soweit lesbar, Inhalt.

Geht ein Knoten verloren, bevor er zustellen konnte, sind seine wartenden Eingaben verloren. Prüfe vor `docker compose down -v`, dass nichts mehr wartet. Die Ausgabe sollte leer sein.

```bash
docker compose exec forms ls /queue/entries
```

## Betrieb

**Status:** Die Seite **Knoten** zeigt letzten Kontakt, übernommenen Stand und die letzte Fehlermeldung. Einzelheiten stehen in `docker compose logs agent` auf dem Knoten.

| Anzeige | Bedeutung |
|---|---|
| aktuell | Der Knoten liefert den Stand des Masters aus |
| gleicht ab | Eine Änderung wird gerade geladen |
| Fehler | Ein Teil des Abgleichs ist fehlgeschlagen. Der bisherige Stand bleibt online, der Knoten versucht es erneut |
| nicht erreichbar | Seit mehr als 90 Sekunden kein Kontakt |

**Updates:** Zuerst den Master aktualisieren, danach die Knoten nacheinander mit `docker compose pull && docker compose up -d`. Passen die Versionen nicht zusammen, behalten Knoten ihren Stand und melden das im Log. Neue Veröffentlichungen und ein neuer Passwortschutz kommen erst nach dem Update der Knoten an.

Ein Knoten aus der Zeit vor der Formular-Warteschlange braucht zusätzlich die aktuelle `docker-compose.yml`. Lade sie wie in Schritt 2 erneut. Mit der alten Datei antworten Formulare bei einem Ausfall weiter mit 503.

Für die [Statistik](statistik.md#zugriffe-der-knoten) brauchen beide Seiten neue Compose-Dateien: der Master `docker-compose.yml` und `compose.nodes.yaml`, jeder Knoten seine `docker-compose.yml`. Mit den alten Dateien liefern Knoten weiter aus, ihre Zugriffe fehlen aber in der Statistik. Sichere eigene Änderungen vor dem Überschreiben.

Die aktuelle `docker-compose.yml` des Knotens schützt außerdem die Steuerung von Caddy durch einen eigenen Socket, begrenzt die Docker-Logs und entzieht allen Diensten unnötige Systemrechte. Lade zuerst das neue Image und starte dann mit der neuen Datei.

**Backup:** Knoten brauchen keines. Ein neuer Knoten lädt alles vom Master. Dafür muss der Master erreichbar sein.

**Knoten abschalten:** Zuerst seine Adresse aus dem DNS entfernen und die Gültigkeitsdauer des Eintrags abwarten. Prüfen, dass keine [Formulareingaben](#formulare-bei-einem-ausfall) mehr warten. Dann im Portal den Zugang widerrufen, auf dem Knoten `docker compose down -v` ausführen. Der Befehl löscht dort auch die Kopien der Schlüssel.

**Verdacht auf Fremdzugriff:** Zugang sofort widerrufen, den VPN-Zugang des Knotens sperren und seine Adresse aus dem DNS nehmen. Der Widerruf stoppt nur den Abgleich. Zertifikate und Schlüssel, die schon auf dem Knoten liegen, müssen widerrufen und neu ausgestellt werden.

## Grenzen

- `http_read.v1` braucht den Master und antwortet bei dessen Ausfall mit 503.
- Zugriffe, die ein Knoten noch nicht übertragen hat, gehen mit ihm verloren.
- Dauert ein Ausfall des Masters länger als 14 Tage oder fällt sehr viel Verkehr an, löscht der Knoten die ältesten Zugriffe vor der Übertragung.
