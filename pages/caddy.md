# Caddy, TLS und DNS

Caddy ist der einzige öffentliche Dienst. Die Konfiguration wird aus der Datenbank erzeugt und nicht von Hand gepflegt.

```bash
# Im Installationsverzeichnis
docker compose exec django python manage.py sync_caddy --print   # Konfiguration ansehen
docker compose exec django python manage.py sync_caddy           # schreiben, mit `caddy validate` prüfen, Caddy neu laden
```

Eine ungültige Konfiguration wird nie geschrieben, der laufende Stand bleibt dann unverändert. Mit `STATICHUB_CADDY_AUTO_SYNC=true` übernimmt Django Änderungen an Domains selbst, sobald sie gespeichert sind. Ein normales Website-Deployment löst nie einen Reload aus: Caddy liefert `domains/<uuid>/live` aus, und nur dieser Zeiger wechselt.

## Was die Konfiguration enthält

| Host | Verhalten |
|---|---|
| Admin-Host | Reverse Proxy zu Django, `/static/` direkt aus dem Dateisystem, `/internal/*` ist gesperrt |
| API-Host | `POST /api/v1/deployments/` und `GET /api/v1/deployments/<uuid>/` über deploy-api, alles andere ergibt 404 |
| `*.<preview-domain>` | Reverse Proxy zu Django, das die Draft-Vorschau ausliefert, `/internal/*` gesperrt |
| je Produktionsdomain | statische Auslieferung aus `domains/<uuid>/live`, `/api/*` per Reverse Proxy zu Django mit der Domain-Kennung |

Der Review-Host ist rein intern und wird nicht öffentlich ausgeliefert.

## DNS

Für den Admin- und den API-Host sowie pro Produktionsdomain ein `A`/`AAAA`-Eintrag auf die VM. Für die Draft-Vorschau ein Wildcard-Eintrag:

```text
*.preview.example.net.   IN  A   203.0.113.10
```

Neue Produktionsdomains müssen vor der Auslieferung im Portal registriert sein, sonst kennt Caddy sie nicht.

## Zertifikate

- **Produktionsdomains:** Caddy holt die Zertifikate automatisch (ACME), sobald die Domain in der Konfiguration steht. Dafür müssen Port 80 und 443 erreichbar und der DNS-Eintrag gesetzt sein.
- **Preview-Hosts:** Standardmäßig nutzt Caddy On-Demand-TLS. Vor jeder Zertifikatsanfrage fragt Caddy den internen Endpunkt `/internal/tls/ask`. Django antwortet nur für registrierte Hosts mit 200, für alles andere mit 404. Der Endpunkt verlangt zusätzlich das Token aus `STATICHUB_INTERNAL_TOKEN` und ist öffentlich über Caddy nicht erreichbar.
- **Wildcard für Vorschauen:** Mit dem optionalen DNS-Modus verwaltet Caddy ein Zertifikat für alle direkten Subdomains der Vorschau. Die Konfiguration der anderen Websites bleibt unverändert. Unbekannte Draft-Adressen werden weiterhin von Django abgewiesen.

## Wildcard über DNS-01 aktivieren

Der Standard `STATICHUB_PREVIEW_TLS_MODE=on_demand` benötigt keine zusätzlichen Dateien. Für `dns` brauchst du den oben gezeigten Wildcard-DNS-Eintrag, Zugang zur DNS-Zone und das folgende Compose-Override. Die Basisdomain selbst wird vom Wildcard-Zertifikat nicht abgedeckt.

1. Wähle genau einen Anbieter und erzeuge ein separates API-Token mit möglichst engem Zugriff.

    | Wert für `STATICHUB_DNS_PROVIDER` | DNS-Zugang |
    |---|---|
    | `hetzner` | [Hetzner Cloud DNS](https://github.com/caddy-dns/hetzner), Token mit Lese- und Schreibrecht für das Projekt mit der DNS-Zone. Möglichst ein eigenes Projekt verwenden. |
    | `cloudflare` | [Cloudflare](https://github.com/caddy-dns/cloudflare), Token mit Zone Read und DNS Edit nur für die betroffene Zone. |

2. Setze in der bestehenden `.env` die folgenden Werte. Das Token selbst gehört ausschließlich in die separate Datei aus Schritt 3.

    ```dotenv
    STATICHUB_PREVIEW_TLS_MODE=dns
    STATICHUB_DNS_PROVIDER=hetzner
    ```

3. Lade das Override neben die `docker-compose.yml` aus dem Setup. Das Beispiel nutzt Bash und fragt das Token ohne Anzeige ab. Vorhandene eigene Overrides vorher zusammenführen.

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

Der einmalige Dienst `caddy-modules` erstellt mit dem offiziellen Builder und xcaddy eine Caddy-Binärdatei für den gewählten Provider. Dazu braucht er Internetzugang, CPU und freien Speicher. Beim ersten Start kann das einige Minuten dauern. Exit-Code 0 ist normal. Weitere Starts verwenden das Volume `caddy-modules`, solange Caddy-Version, Modulversion und Architektur passen. Bei Updates auch das Override aktualisieren. Die Versionen stehen in `compose.dns.yaml`. Django und Caddy lesen dieselbe Binärdatei. Nur Caddy erhält das DNS-Token. Die lokale Konfigurationsprüfung testet keine DNS-Rechte.

Das Token separat sichern. Es ist nicht Teil von `backup.sh`. Nach einem Restore muss es vor dem Start wieder vorliegen. Nach einer Token-Rotation den Container mit `docker compose up -d --force-recreate caddy` neu erstellen. Bei Anbieterwechsel auch Django neu erstellen. Für die Rückkehr zum Standard das DNS-Override entfernen, `STATICHUB_PREVIEW_TLS_MODE=on_demand` setzen und `docker compose up -d --force-recreate django caddy` ausführen.

`dns_persist` ist für eine spätere Unterstützung von dns-persist-01 reserviert. Die Konfigurationsprüfung lehnt diesen Wert ausdrücklich ab. Es gibt keinen stillen Wechsel auf ein anderes Verfahren.

## Umgebung

| Variable | Zweck |
|---|---|
| `STATICHUB_ADMIN_HOST`, `STATICHUB_API_HOST`, `STATICHUB_REVIEW_HOST`, `STATICHUB_PREVIEW_DOMAIN` | [Hostnamen und DNS-Beispiele](setup.md#welche-hostnamen-gehoren-wohin) |
| `STATICHUB_INTERNAL_TOKEN` | Geheimnis für den internen TLS-Endpunkt (Django und Caddy lesen denselben Wert) |
| `STATICHUB_CADDY_BIN` | Pfad zu `caddy` im Django-Container, aktiviert Prüfung und Reload (im Compose gesetzt) |
| `STATICHUB_CADDY_ADMIN` | Adresse der Caddy-Admin-Schnittstelle (`caddy:2019`). Django lädt Caddy darüber im internen Docker-Netz neu, der Port wird nie veröffentlicht |
| `STATICHUB_CADDY_CONFIG` | Zieldatei der erzeugten Caddyfile |
| `STATICHUB_CADDY_AUTO_SYNC` | Konfiguration bei Domain-Änderungen automatisch übernehmen |
| `STATICHUB_RELEASE_ROOT`, `STATICHUB_CADDY_RELEASE_ROOT` | Release-Speicher aus Sicht von Django und von Caddy |
| `STATICHUB_UPSTREAM` | Adresse des Django-Dienstes im Docker-Netz (`django:8000`), nie öffentlich |

Der Release-Speicher (Volume `releases`) ist im Caddy-Container nur lesbar eingebunden. Schreibzugriffe liegen allein bei Django. Die internen Adressen und Pfade sind in der Compose-Datei voreingestellt. Trage die Hostnamen und Geheimnisse in `.env` ein.
