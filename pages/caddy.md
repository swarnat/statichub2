# Caddy, TLS und DNS

[Deployment-Templates](templates.md) verarbeitet der Deployment-Worker einmal vor der Aktivierung. Caddy liefert die erzeugten Dateien statisch aus. Aktiviere dafür keine Caddy-Direktive `templates`.

Caddy ist der einzige öffentliche Dienst. Die Konfiguration wird aus der Datenbank erzeugt und nicht von Hand gepflegt.

```bash
# Im Installationsverzeichnis
docker compose exec django python manage.py sync_caddy --print   # Konfiguration ansehen
docker compose exec django python manage.py sync_caddy           # schreiben, mit `caddy validate` prüfen, Caddy neu laden
```

Eine ungültige Konfiguration wird nie geschrieben, der laufende Stand bleibt dann unverändert. Mit `STATICHUB_CADDY_AUTO_SYNC=true` übernimmt Django Änderungen an Domains selbst, sobald sie gespeichert sind. Schlägt das Laden fehl, meldet es das Portal beim Speichern der Einstellungen. Der nächste Aufruf von `sync_caddy` versucht es erneut. Ein normales Website-Deployment löst nie einen Reload aus: Caddy liefert `domains/<uuid>/live` aus, und nur dieser Zeiger wechselt.

## Vor der ersten Veröffentlichung

Solange der Live-Zeiger fehlt, liefert Caddy auf der Produktionsdomain unter `/` und `/index.html` eine Baustellenseite mit HTTP 200 aus. Sie enthält keine externen Ressourcen. `noindex` weist Suchmaschinen an, die Seite nicht zu indexieren. `no-store` verhindert das Zwischenspeichern. Andere fehlende Dateien liefern weiterhin 404.

Ein Draft bleibt bis zur Freigabe privat. Mit der ersten Live-Schaltung ersetzt die Website automatisch die Baustellenseite, ohne Caddy-Reload. Erscheint die Baustellenseite auf einer bereits veröffentlichten Domain, prüfe den Live-Zeiger und das Release-Volume.

## Was die Konfiguration enthält

| Host | Verhalten |
|---|---|
| Admin-Host | Reverse Proxy zu Django, `/static/` direkt aus dem Dateisystem, `/internal/*` ist gesperrt. Requests bis 2 MB, Medien für den KI-Editor bis zum dortigen Limit |
| API-Host | `POST /api/v1/deployments/` und `GET /api/v1/deployments/<uuid>/` über `deploy-api` (Slim über `django`), alles andere ergibt 404 |
| `*.<preview-domain>` | Reverse Proxy zu Django, das Draft und Live-Stand passwortgeschützt ausliefert, `/internal/*` gesperrt, Requests bis 2 MB |
| je Produktionsdomain | optional [Passwortschutz](portal.md#live-website-mit-passwort-schutzen) vor allen Inhalten, statische Auslieferung aus `domains/<uuid>/live`, `/api/*` bei aktivierten Funktionen per Reverse Proxy zu Django mit der Domain-Kennung, sonst 404 |

Caddy nimmt Formulare und Funktionsaufrufe erst vollständig an und gibt sie dann an Django weiter. So können langsame oder absichtlich hängende Verbindungen das Portal nicht blockieren.

Der Browser für Screenshots läuft intern ohne eigene DNS-Adresse. Auf öffentlichen Vorschauadressen prüft Django die Basic-Auth-Zugangsdaten für den aktiven Draft und den Live-Stand.

## DNS

Für den Admin- und den API-Host sowie pro Produktionsdomain ein `A`/`AAAA`-Eintrag auf die VM. Für die Vorschauadressen von Draft und Live-Stand brauchst du zusätzlich einen Wildcard-Eintrag.

```text
*.preview.example.net.   IN  A   203.0.113.10
```

Neue Produktionsdomains müssen vor der Auslieferung im Portal registriert sein, sonst kennt Caddy sie nicht.

## Zertifikate

- **Produktionsdomains:** Caddy holt die Zertifikate automatisch (ACME), sobald die Domain in der Konfiguration steht. Dafür müssen Port 80 und 443 erreichbar und der DNS-Eintrag gesetzt sein.
- **Domain zeigt noch auf einen anderen Server:** Schalte die Anforderung für diese Domain aus, siehe [Website vor der DNS-Umstellung aufbauen](#website-vor-der-dns-umstellung-aufbauen).
- **Mit Auslieferungsknoten:** Der Master bestellt die Zertifikate der Produktionsdomains ausschließlich über HTTP-01 und verteilt sie. Siehe [Auslieferungsknoten](knoten.md#zertifikate).
- **Preview-Hosts:** Standardmäßig nutzt Caddy On-Demand-TLS. Vor jeder Zertifikatsanfrage fragt Caddy den internen Endpunkt `/internal/tls/ask`. Django antwortet nur für registrierte Hosts mit 200, für alles andere mit 404. Der Endpunkt verlangt zusätzlich ein Token, das StaticHub aus `STATICHUB_INTERNAL_TOKEN` ableitet, und ist öffentlich über Caddy nicht erreichbar. Caddy fragt direkt bei `STATICHUB_UPSTREAM` (im Compose-Betrieb `django:8000`) per HTTP an. Django erlaubt diesen Host deshalb automatisch und leitet diese eine Abfrage nicht auf HTTPS um.
- **Wildcard für Vorschauen:** Mit dem optionalen DNS-Modus verwaltet Caddy ein Zertifikat für alle direkten Subdomains der Vorschau. Die Konfiguration der anderen Websites bleibt unverändert. Unbekannte Vorschauadressen werden weiterhin von Django abgewiesen.

### Website vor der DNS-Umstellung aufbauen

Zeigt eine Produktionsdomain noch auf den bisherigen Server, kann Let's Encrypt sie nicht prüfen. Caddy versucht es trotzdem immer wieder und kann dabei die Limits von Let's Encrypt erreichen.

1. Entferne beim Anlegen der Domain den Haken bei **HTTPS-Zertifikat anfordern**. Bei einer bestehenden Domain findest du ihn als Plattform-Admin unter **Einstellungen**. Laufende Versuche enden sofort. Im Kopf der Domain steht dann **Zertifikat aus**.
2. Baue die Website auf. Entwürfe und den [Live-Stand](freigabe.md#live-stand-ansehen) öffnest du über ihre Vorschauadressen. Diese haben eigene Zertifikate und sind von der Einstellung nicht betroffen.
3. Stelle den DNS-Eintrag auf StaticHub um und warte, bis die bisherige Gültigkeitsdauer (TTL) abgelaufen ist.
4. Setze den Haken unter **Einstellungen** wieder. Caddy bestellt das Zertifikat sofort.

Solange die Anforderung aus ist, verwendet Caddy für die Domain ein selbst ausgestelltes Zertifikat. Browser warnen davor. Schalte sie deshalb nicht für eine Website aus, die bereits über StaticHub erreichbar ist.

Die Auslieferung durch Caddy selbst kannst du vor der Umstellung so prüfen. `-k` übergeht die Zertifikatswarnung:

```bash
curl -k --resolve www.example.org:443:<IP-des-Servers> https://www.example.org/
```

## Wildcard über DNS-01 aktivieren

Der Standard `STATICHUB_PREVIEW_TLS_MODE=on_demand` benötigt keine zusätzlichen Dateien. Für `dns` brauchst du den oben gezeigten Wildcard-DNS-Eintrag, Zugang zur DNS-Zone oder eine eingerichtete Delegation und das folgende Compose-Override. Die Basisdomain selbst wird vom Wildcard-Zertifikat nicht abgedeckt.

1. Wähle genau einen Anbieter und erstelle separate Zugangsdaten mit möglichst engem Zugriff.

    | Wert für `STATICHUB_DNS_PROVIDER` | Inhalt von `caddy-dns.token` in dieser Reihenfolge |
    |---|---|
    | `hetzner` | [Hetzner Cloud DNS](https://github.com/caddy-dns/hetzner), Token mit Lese- und Schreibrecht für das Projekt mit der DNS-Zone. Möglichst ein eigenes Projekt verwenden. |
    | `cloudflare` | [Cloudflare](https://github.com/caddy-dns/cloudflare), Token mit Zone Read und DNS Edit nur für die betroffene Zone. |
    | `ionos` | [IONOS](https://github.com/caddy-dns/ionos), ein API-Schlüssel im Format `Präfix.Secret`. Der Schlüssel kann auf alle Zonen des Kontos zugreifen. |
    | `digitalocean` | [DigitalOcean](https://github.com/caddy-dns/digitalocean), ein API-Token mit DNS-Lese- und Änderungsrechten. |
    | `desec` | [deSEC](https://github.com/caddy-dns/desec), ein Token für die betroffene Zone. |
    | `duckdns` | [DuckDNS](https://github.com/caddy-dns/duckdns), ein Token für die eigene DuckDNS-Domain. Als Vorschaubasis den registrierten Namen wie `beispiel.duckdns.org` verwenden. |
    | `netcup` | [Netcup](https://github.com/caddy-dns/netcup), drei Zeilen mit Kundennummer, API-Key und API-Passwort. Caddy wartet bis zu 20 Minuten auf DNS-Änderungen. |
    | `inwx` | [INWX](https://github.com/caddy-dns/inwx), zwei Zeilen mit Benutzername und Passwort. Falls erforderlich das TOTP-Secret als dritte Zeile ergänzen. |
    | `rfc2136` | [RFC 2136](https://github.com/caddy-dns/rfc2136), vier Zeilen mit autoritativem Server samt Port (z. B. `192.0.2.1:53`), TSIG-Schlüsselname, Algorithmus (z. B. `hmac-sha256`) und Base64-Schlüssel. Updates auf den TXT-Eintrag der Challenge beschränken. |
    | `acmedns` | [ACME-DNS](https://github.com/caddy-dns/acmedns), eine JSON-Datei nach dem Beispiel unten. |

2. Setze in der bestehenden `.env` die folgenden Werte. Der Dateiinhalt gehört ausschließlich in die separate Datei aus Schritt 3.

    ```dotenv
    STATICHUB_PREVIEW_TLS_MODE=dns
    STATICHUB_DNS_PROVIDER=hetzner
    ```

3. Lade das Override neben die `docker-compose.yml` aus dem Setup. Das Bash-Beispiel gilt für Anbieter mit einem einzelnen Token. Für mehrzeilige Zugangsdaten oder JSON ersetze die drei Befehle von `read` bis `unset` durch das Anlegen der Datei mit einem geschützten Editor. Pro Feld eine Zeile mit Unix-Zeilenende, ohne Feldnamen, Anführungszeichen oder Leerzeilen. Vorhandene eigene Overrides vorher zusammenführen.

    ```bash
    umask 077
    quelle=https://raw.githubusercontent.com/swarnat/statichub2/main/deploy
    curl -fsSL "$quelle/compose.dns.yaml" -o docker-compose.override.yml
    read -rsp 'DNS-Token eingeben: ' dns_token
    printf '%s' "$dns_token" > caddy-dns.token
    unset dns_token
    chmod 600 caddy-dns.token
    docker compose config --services
    ```

4. Prüfe, dass `caddy-modules` aufgeführt wird. Starte das neue Image und prüfe die Ausstellung.

    ```bash
    docker compose pull django caddy caddy-modules
    docker compose up -d
    docker compose logs --tail 100 caddy-modules caddy
    docker compose exec caddy /modules/caddy list-modules | grep dns.providers
    ```

### Delegation mit ACME-DNS

Registriere für die Preview-Basis einen eigenen Zugang über `POST /register` beim gewählten ACME-DNS-Dienst. Setze einmalig einen CNAME von `_acme-challenge.preview.example.net.` auf den zurückgegebenen Wert `fulldomain`. Der Wildcard-Eintrag für den Webserver bleibt bestehen. Übernimm die drei Felder aus der Antwort und ergänze die HTTPS-Basisadresse des Dienstes in `caddy-dns.token`.

```json
{
  "username": "<username>",
  "password": "<password>",
  "subdomain": "<subdomain>",
  "server_url": "https://auth.example.net"
}
```

### Betrieb und Updates

Der einmalige Dienst `caddy-modules` erstellt mit dem offiziellen Builder und xcaddy eine Caddy-Binärdatei für den gewählten Provider. Dazu braucht er Internetzugang, CPU und freien Speicher. Beim ersten Start kann das einige Minuten dauern. Exit-Code 0 ist normal. Weitere Starts verwenden das Volume `caddy-modules`, solange Caddy-Version, Modulversion und Architektur passen. Bei Updates auch das Override aktualisieren. Die Versionen stehen in `compose.dns.yaml`. Django und Caddy lesen dieselbe Binärdatei. Nur Caddy erhält die DNS-Zugangsdaten. Die lokale Konfigurationsprüfung testet keine DNS-Rechte.

Die Zugangsdaten separat sichern. Es ist nicht Teil von `backup.sh`. Nach einem Restore muss es vor dem Start wieder vorliegen. Nach einem Wechsel der Zugangsdaten den Container mit `docker compose up -d --force-recreate caddy` neu erstellen. Bei Anbieterwechsel auch Django neu erstellen. Für die Rückkehr zum Standard das DNS-Override entfernen, `STATICHUB_PREVIEW_TLS_MODE=on_demand` setzen und `docker compose up -d --force-recreate django caddy` ausführen.

`dns_persist` ist für eine spätere Unterstützung von dns-persist-01 reserviert. Die Konfigurationsprüfung lehnt diesen Wert ausdrücklich ab. Es gibt keinen stillen Wechsel auf ein anderes Verfahren.

## Umgebung

| Variable | Zweck |
|---|---|
| `STATICHUB_BASE_DOMAIN`, `STATICHUB_ADMIN_HOST`, `STATICHUB_API_HOST`, `STATICHUB_PREVIEW_DOMAIN` | [Hostnamen und DNS-Beispiele](setup.md#hostnamen-und-dns) |
| `STATICHUB_INTERNAL_TOKEN` | Geheimnis für den internen TLS-Endpunkt (Django und Caddy lesen denselben Wert) |
| `STATICHUB_CADDY_BIN` | Pfad zu `caddy` im Django-Container, aktiviert Prüfung und Reload (im Compose gesetzt) |
| `STATICHUB_CADDY_ADMIN` | Adresse der Caddy-Admin-Schnittstelle, in den Compose-Dateien der Socket `unix//run/caddy-admin/admin.sock`. Nur `django` und `caddy` haben das Volume dafür. Ältere Compose-Dateien mit `caddy:2019` funktionieren weiter, dann ist die Schnittstelle aber für alle Container im Docker-Netz offen |
| `STATICHUB_CADDY_CONFIG` | Zieldatei der erzeugten Caddyfile |
| `STATICHUB_CADDY_AUTO_SYNC` | Konfiguration bei Domain-Änderungen automatisch übernehmen |
| `STATICHUB_RELEASE_ROOT`, `STATICHUB_CADDY_RELEASE_ROOT` | Release-Speicher aus Sicht von Django und von Caddy |
| `STATICHUB_ACME_DIRECTORY` | Optional ein anderes ACME-Verzeichnis, zum Beispiel für Tests `https://acme-staging-v02.api.letsencrypt.org/directory`. Leer gilt der Standard von Caddy |
| `STATICHUB_UPSTREAM` | Adresse des Django-Dienstes im Docker-Netz (`django:8000`), nie öffentlich |

Der Release-Speicher (Volume `releases`) ist im Caddy-Container nur lesbar eingebunden. Schreibzugriffe liegen allein bei Django. Die internen Adressen und Pfade sind in der Compose-Datei voreingestellt. Trage die Hostnamen und Geheimnisse in `.env` ein.
