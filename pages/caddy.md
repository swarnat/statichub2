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

Der Browser für Screenshots läuft intern ohne eigene DNS-Adresse. Auf öffentlichen Vorschauadressen prüft Django die Basic-Auth-Zugangsdaten für den aktiven Draft.

## DNS

Für den Admin- und den API-Host sowie pro Produktionsdomain ein `A`/`AAAA`-Eintrag auf die VM. Für die Draft-Vorschau ein Wildcard-Eintrag:

```text
*.preview.example.net.   IN  A   203.0.113.10
```

Neue Produktionsdomains müssen vor der Auslieferung im Portal registriert sein, sonst kennt Caddy sie nicht.

## Zertifikate

- **Produktionsdomains:** Caddy holt die Zertifikate automatisch (ACME), sobald die Domain in der Konfiguration steht. Dafür müssen Port 80 und 443 erreichbar und der DNS-Eintrag gesetzt sein.
- **Preview-Hosts:** Standardmäßig nutzt Caddy On-Demand-TLS. Vor jeder Zertifikatsanfrage fragt Caddy den internen Endpunkt `/internal/tls/ask`. Django antwortet nur für registrierte Hosts mit 200, für alles andere mit 404. Der Endpunkt verlangt zusätzlich das Token aus `STATICHUB_INTERNAL_TOKEN` und ist öffentlich über Caddy nicht erreichbar.
- **Wildcard-Zertifikat (alternativ):** Wer lieber ein Zertifikat für `*.preview.example.net` verwendet, braucht eine DNS-Challenge und ein Caddy-Build mit dem Plugin des DNS-Anbieters. Dann ersetzt man im Preview-Block `tls { on_demand }` durch `tls { dns <anbieter> {env.DNS_API_TOKEN} }`. Das Token gehört in die Umgebung des Caddy-Containers, nie in die Datei.

## Umgebung

| Variable | Zweck |
|---|---|
| `STATICHUB_BASE_DOMAIN`, `STATICHUB_ADMIN_HOST`, `STATICHUB_API_HOST`, `STATICHUB_PREVIEW_DOMAIN` | [Hostnamen und DNS-Beispiele](setup.md#welche-hostnamen-gehoren-wohin) |
| `STATICHUB_INTERNAL_TOKEN` | Geheimnis für den internen TLS-Endpunkt (Django und Caddy lesen denselben Wert) |
| `STATICHUB_CADDY_BIN` | Pfad zu `caddy` im Django-Container, aktiviert Prüfung und Reload (im Compose gesetzt) |
| `STATICHUB_CADDY_ADMIN` | Adresse der Caddy-Admin-Schnittstelle (`caddy:2019`). Django lädt Caddy darüber im internen Docker-Netz neu, der Port wird nie veröffentlicht |
| `STATICHUB_CADDY_CONFIG` | Zieldatei der erzeugten Caddyfile |
| `STATICHUB_CADDY_AUTO_SYNC` | Konfiguration bei Domain-Änderungen automatisch übernehmen |
| `STATICHUB_RELEASE_ROOT`, `STATICHUB_CADDY_RELEASE_ROOT` | Release-Speicher aus Sicht von Django und von Caddy |
| `STATICHUB_UPSTREAM` | Adresse des Django-Dienstes im Docker-Netz (`django:8000`), nie öffentlich |

Der Release-Speicher (Volume `releases`) ist im Caddy-Container nur lesbar eingebunden. Schreibzugriffe liegen allein bei Django. Die internen Adressen und Pfade sind in der Compose-Datei voreingestellt. Trage die Hostnamen und Geheimnisse in `.env` ein.
