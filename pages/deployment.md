# Deployment und Rollback

Für vollständige Pipelines siehe [CI/CD-Integrationen](ci.md). Die folgenden Beispiele verwenden `api.example.com` als API-Host.

## Ablauf

Die CI baut die Website und lädt den fertigen Webroot als `zip` oder `tar.gz` hoch. Der Name des Ausgabeordners ist beliebig, die Wurzel des Archivs wird zur Wurzel der Website. Eine [kopierbare GitLab-Konfiguration](https://github.com/swarnat/statichub2/blob/main/examples/gitlab-ci.yml) verwendet das Alpine-Image `swarnat/statichub:deploy-1`. Zum Ausprobieren ohne eigene Website liegt die fertig gepackte Beispielseite unter `examples/plain-site.zip` (Quellen in `examples/plain-site/`).

```bash
curl --fail-with-body -X POST https://api.example.com/api/v1/deployments/ \
  -H "Authorization: Bearer $STATICHUB_TOKEN" \
  -H "Idempotency-Key: $CI_PIPELINE_ID-$CI_JOB_ID" \
  -H "X-StaticHub-Commit: $CI_COMMIT_SHA" \
  --data-binary @site.tar.gz
```

Die Domain ergibt sich ausschließlich aus dem Token. Ein Token kann nur für seine eigene Domain hochladen und hat sonst keine Rechte.

| Header | Bedeutung |
|---|---|
| `Authorization: Bearer …` | Deploy-Token der Domain (Pflicht) |
| `Idempotency-Key` | Wiederholter Upload mit gleichen Daten liefert dieselbe Revision, andere Daten mit gleicher Kennung ergeben `409` |
| `X-StaticHub-Commit`, `X-StaticHub-Pipeline` | Herkunft, wird mit der Revision gespeichert |
| `X-StaticHub-SHA256` | Prüfsumme des Archivs, wird serverseitig geprüft |

## Antworten

Die Produktionskonfiguration nutzt eine eigene Upload-API und einen Hintergrundprozess. HTTP 202 bestätigt nur den Empfang. Frage die relative Adresse aus `status_url` am selben API-Host mit einem gültigen Token derselben Domain ab.

```bash
curl -fsS -H "Authorization: Bearer $STATICHUB_TOKEN" "https://api.example.com$status_url"
```

Warte bei `queued` oder `running` zwei Sekunden. Nur `completed` mit Revisionsnummer bestätigt die Verarbeitung. `failed` enthält `error` und `message`. Dann muss der CI-Job fehlschlagen. Der [Deploy-Client](ci.md) wartet bis zu zehn Minuten zuzüglich der letzten Statusabfrage. Ein CI-Timeout storniert keinen Auftrag. Pro Domain sind vier offene Aufträge möglich. Ein Widerruf des Tokens oder ein Wechsel des Freigabemodus vor Verarbeitung verhindert die Veröffentlichung.


| Status | Bedeutung |
|---|---|
| `202` | Auftrag angenommen oder wiedergefunden |
| `200` | Statusabfrage |
| `201` / `200` | Lokaler synchroner Modus ohne `STATICHUB_ASYNC_DEPLOYMENTS` |
| `400` | Prüfsumme oder Metadaten ungültig. Archivfehler erscheinen im Jobstatus |
| `401` | Token fehlt, ist ungültig oder widerrufen |
| `409` | Idempotenzkennung mit anderen Daten verwendet |
| `413` | Archiv zu groß |
| `507` | Warteschlange voll oder zu wenig freier Speicher, der bisherige Stand bleibt unverändert |

## Archivprüfung

Erlaubt sind nur reguläre Dateien und Verzeichnisse. Abgelehnt werden unter anderem Pfade mit `..`, absolute Pfade, Symlinks, Hardlinks, Gerätedateien, doppelte Einträge, verschlüsselte oder beschädigte Archive sowie Archive über den Größen- und Dateilimits. Entpackt wird zuerst in einen privaten Staging-Bereich. Erst nach erfolgreicher Prüfung wird der Stand in den Release-Speicher übernommen.

Die Grenzen sind über Umgebungsvariablen einstellbar: `STATICHUB_UPLOAD_MAX_BYTES`, `STATICHUB_UNPACKED_MAX_BYTES`, `STATICHUB_UNPACKED_MAX_FILE_BYTES`, `STATICHUB_UNPACKED_MAX_FILES`, `STATICHUB_MIN_FREE_BYTES`.

## Release-Speicher

Ordner werden nach UUIDs benannt, nie nach dem Hostnamen. Der Hostname lässt sich deshalb später ändern, ohne Dateien zu verschieben. Alle Dateien einer Domain liegen unter ihrem eigenen Ordner, die UUID zeigt der Admin an (Domains, Spalte „Uuid“).

```text
artifacts/<domain-uuid>-<inhalts-hash>/      Webroot dieser Domain
blobs/<domain-uuid>/<präfix>/<sha256>        schreibgeschützte Dateien dieser Domain
domains/<domain-uuid>/revisions/<rev-uuid>   Verweis auf den Artefakt-Ordner
domains/<domain-uuid>/live                   Live-Zeiger, maßgeblicher Live-Stand
.staging/                                    private Zwischenablage laufender Uploads
```

Die Auslieferung zeigt pro Domain auf `domains/<domain-uuid>/live`. Die Zuordnung Hostname zu UUID erzeugt die Caddy-Konfiguration aus der Datenbank. Revisionen werden nie automatisch gelöscht, auch ersetzte nicht.

### Deduplizierung

StaticHub speichert identische Dateien als Hardlinks im selben Release-Volume. Nur Revisionen derselben Domain-UUID teilen Daten, auch wenn zwei Websites vollständig identisch sind. Die UUID bleibt bei Umbenennung der Domain erhalten. Beim Entpacken berechnet StaticHub SHA-256. Vor der Wiederverwendung einer Datei prüft es Typ, Schreibschutz, Länge und SHA-256. Bereits vorhandene Webroots werden gegen die Dateiliste und die Prüfsummen des Uploads geprüft. Bei Abweichungen bricht das Deployment ab. Am Hardlink-Limit des Dateisystems bleibt eine eigenständige Kopie bestehen.

Dateien im Release-Volume niemals von Hand bearbeiten. Eine Änderung am gemeinsamen Inode würde mehrere historische Stände derselben Domain betreffen. Für Änderungen immer ein neues Archiv hochladen. Der Platz für Upload und Entpacken wird weiterhin benötigt. Das Volume muss Hardlinks und atomare Umbenennungen unterstützen.

## Rollback

```bash
docker compose exec django python manage.py rollback_domain verein.example.de 3
```

Aktiviert Revision 3 ohne Neubau und schreibt einen Audit-Eintrag (im Admin unter „Release events“). Zulässig sind nur zuvor direkt veröffentlichte oder freigegebene Revisionen derselben Domain. Das gilt auch mit `--allow-missing`.

## Wiederherstellung nach einem Abbruch

Dateisystem-Wechsel und Datenbank-Commit lassen sich nicht gemeinsam abschließen. Der Live-Zeiger ist deshalb maßgeblich. Nach einem Absturz oder Neustart gleicht dieser Befehl beides an:

```bash
docker compose exec django python manage.py reconcile_releases
```

Der Befehl legt außerdem fehlende Revisionsverweise neu an. Zeigt der Zeiger auf eine bekannte Revision, übernimmt die Datenbank ihn. Fehlt der Zeiger oder zeigt er auf eine unbekannte Revision, wird er aus der Datenbank neu gesetzt. Jede Korrektur steht im Audit.
