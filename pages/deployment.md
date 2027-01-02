# Deployment und Rollback

Für [Datenquellen](datenquellen.md) lädt die CI die privaten Definitionen mit dem vollständigen Template- oder Hugo-Projekt hoch. Nach einem Rollback im Portal unter **Datenquellen** die pausierten Abrufe bewusst wieder aufnehmen.

Für vollständige Pipelines siehe [CI/CD-Integrationen](ci.md). Die folgenden Beispiele verwenden `api.example.com` als API-Host.

## Ablauf

Ohne Manifest wird die Wurzel des Archivs zur Wurzel der Website. Mit [Deployment-Templates](templates.md) bilden die erzeugten Seiten und der Inhalt von `public/` den Webroot. Ein [Hugo-Projekt](hugo.md) mit `.statichub/hugo.json` baut StaticHub selbst. Für den Upload brauchst du nur ein ZIP- oder tar.gz-Archiv und das Deploy-Token der Zieldomain. Ein eigener Docker-Client ist optional. [Vergleiche curl, Deploy-Image und Shell-Skript](ci.md#welcher-upload-passt-zu-meiner-pipeline), bevor du den Upload in die CI einbindest.

## Projektdateien in .statichub

Für eine fertige Website genügt der öffentliche Ausgabeordner. Wenn StaticHub die Website baut, legst du seine Konfiguration im Projektordner unter `.statichub/` ab.

| Datei | Zweck |
|---|---|
| `.statichub/hugo.json` oder `.statichub/templates.json` | Genau ein Manifest für den Bau |
| `.statichub/sources/<name>.json` | Definition einer [Datenquelle](datenquellen.md) |
| `.statichub/preview/<name>.json` | Lokale Beispielantwort für Template-Vorschauen |
| `.statichub/uploads.yaml` | Optionale [Uploadordner des Editors](editor.md) |

Pfade in JSON beginnen am Projektstamm. Die Website-Inhalte bleiben an ihren bisherigen Orten, etwa `hugo.yaml`, `data/` oder `_data/site.json`. StaticHub liefert den Ordner `.statichub/` nicht aus. Bei einer fertigen Website entfernt es eine mitgelieferte `.statichub/uploads.yaml`. Weitere Dateien in diesem Ordner ohne Manifest führen zum Abbruch.

**Umstellung bestehender Projekte**
Aktualisiere zuerst StaticHub. Ältere Server erkennen die neuen Manifeste nicht und könnten Quellen veröffentlichen. Die bisherigen Namen `statichub.hugo.json` und `statichub.templates.json` im Stamm sowie bisherige Quellpfade funktionieren weiter. Verschiebe beim Umstieg das Manifest, die Definitionen und gegebenenfalls Beispieldaten gemeinsam. Passe `sources` und `preview_file` an. Zwei Manifeste im selben Archiv führen zum Abbruch. Geänderte Definitionen brauchen eine neue Freigabe.

Prüfe in der CI nach dem Verpacken und vor dem Upload, dass das erwartete Manifest enthalten ist. Ein Platzhalter wie `*` lässt versteckte Ordner aus. Fehlt der ganze Ordner, kann StaticHub die Quellen für eine fertige Website halten. Ein Upload mit aktualisiertem Template-Renderer ist für weitere automatische Template-Abrufe erforderlich.

## Minimaler Upload mit curl

Hast du schon ein Archiv, überspringe das Packen. Für einen fertigen Ordner `dist/` kannst du unter Linux mit Bash und GNU tar alle regulären Dateien einschließlich versteckter Dateien einpacken. Verwende einen separaten Ausgabeordner ohne Secrets oder Links. Das Beispiel lässt Links und leere Verzeichnisse aus.

```bash
set -eo pipefail
(cd dist && find . -type f -print0 | tar -czf ../site.tar.gz --null -T -)
```

Setze `STATICHUB_TOKEN` als geschütztes CI-Secret und ersetze den API-Host. Zum Ausprobieren kannst du statt `@site.tar.gz` auch `@examples/plain-site.zip` verwenden. Der Aufruf löst ein echtes Deployment aus.

```bash
set +x
curl --fail-with-body https://api.example.com/api/v1/deployments/ \
  -H "Authorization: Bearer $STATICHUB_TOKEN" \
  -H "Content-Type: application/octet-stream" \
  --data-binary @site.tar.gz
```

**HTTP 202 bestätigt nur die Annahme.** Prüfe anschließend die [Statusadresse](#antworten). Wer nur den Upload ausführt, kann trotz fehlerhaftem Archiv einen grünen CI-Job erhalten.

## Optionale Header

Die Domain ergibt sich aus dem Token. Für Commit, Pipeline, Prüfsumme und Wiederholungen kannst du den Aufruf gezielt erweitern.

| Header | Bedeutung |
|---|---|
| `Authorization: Bearer …` | Deploy-Token der Domain (Pflicht) |
| `Idempotency-Key` | Wiederholter Upload mit gleichen Daten liefert dieselbe Revision, andere Daten mit gleicher Kennung ergeben `409` |
| `X-StaticHub-Commit`, `X-StaticHub-Pipeline` | Herkunft, wird mit der Revision gespeichert |
| `X-StaticHub-SHA256` | Prüfsumme des Archivs, wird serverseitig geprüft |

### Prüfsumme und Token-Schutz mit curl

Die Prüfsumme kostet einen zusätzlichen Befehl und einen Lesedurchlauf über das fertige Archiv. StaticHub vergleicht den übermittelten Wert mit den empfangenen Bytes und lehnt Abweichungen mit HTTP 400 ab. Vor dem Entpacken prüft der Worker das gespeicherte Archiv erneut gegen den beim Empfang berechneten Hash. Bei einer Abweichung meldet der Job `failed`. Die Prüfung sagt nichts darüber aus, ob der Inhalt als Website geeignet ist.

Im Minimalbeispiel deaktiviert `set +x` die Shell-Befehlsausgabe. Das Token kann trotzdem als Argument von curl in der Prozessliste erscheinen. Gerade auf gemeinsam genutzten Runnern empfiehlt sich `--header @-`. Damit liest curl den Header über die Standardeingabe. Schütze das CI-Secret weiterhin vor fremden Jobs und Logausgaben.

Dieses GitLab-Beispiel kombiniert beide Ergänzungen mit der Herkunft des Builds. Verwende es **anstelle** des Minimalaufrufs. Für einen erneuten Versuch desselben Uploads behalte die Kennung und das exakte Archiv bei. Schon geänderte Zeitstempel im Archiv können sonst HTTP 409 auslösen.

```bash
set +x
set -eo pipefail
digest=$(sha256sum site.tar.gz)
printf 'Authorization: Bearer %s\n' "$STATICHUB_TOKEN" |
  curl -q --fail-with-body https://api.example.com/api/v1/deployments/ \
    --header @- \
    -H "Content-Type: application/octet-stream" \
    -H "X-StaticHub-SHA256: ${digest%% *}" \
    -H "X-StaticHub-Commit: $CI_COMMIT_SHA" \
    -H "X-StaticHub-Pipeline: $CI_PIPELINE_URL" \
    -H "Idempotency-Key: $CI_PIPELINE_ID" \
    --data-binary @site.tar.gz
```

Die Pipeline-ID genügt bei einem Upload pro Domain und Pipeline. Für mehrere Uploads an dieselbe Domain ergänze eine eindeutige Kennung pro Artefakt.

## Antworten

Die Upload-API und der Hintergrundprozess laufen im Standard in separaten Containern und bei Slim gemeinsam im Django-Container. HTTP 202 bestätigt nur den Empfang. Übernimm den relativen Pfad aus dem JSON-Feld `status_url` in die Shell-Variable `status_url`. Frage ihn am selben API-Host mit einem gültigen Token derselben Domain ab.

```bash
set +x
printf 'Authorization: Bearer %s\n' "$STATICHUB_TOKEN" |
  curl -q -fsS --header @- "https://api.example.com$status_url"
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

Erlaubt sind nur reguläre Dateien und Verzeichnisse. Abgelehnt werden unter anderem Pfade mit `..`, absolute Pfade, Symlinks, Hardlinks, Gerätedateien, doppelte Einträge, verschlüsselte oder beschädigte Archive sowie Archive über den Größen- und Dateilimits. Auch sehr viele Ordner und übergroße Kopfdaten im Archiv führen zur Ablehnung. Entpackt wird zuerst in einen privaten Staging-Bereich. Erst nach erfolgreicher Prüfung wird der Stand in den Release-Speicher übernommen.

Die Grenzen sind über Umgebungsvariablen einstellbar: `STATICHUB_UPLOAD_MAX_BYTES`, `STATICHUB_UNPACKED_MAX_BYTES`, `STATICHUB_UNPACKED_MAX_FILE_BYTES`, `STATICHUB_UNPACKED_MAX_FILES`, `STATICHUB_MIN_FREE_BYTES`.

## Release-Speicher

Ordner werden nach UUIDs benannt, nie nach dem Hostnamen. Der Hostname lässt sich deshalb später ändern, ohne Dateien zu verschieben. Alle Dateien einer Domain liegen unter ihrem eigenen Ordner, die UUID zeigt der Admin an (Domains, Spalte „Uuid“).

```text
originals/<uuid-hex>/<archiv-sha256>         privater Upload von Template- und Hugo-Projekten
hugo-cache/<uuid-hex>.tar                    berechnete Bilder des Hugo-Projekts
churchtools-images/<uuid-hex>/               Bilder aus der Datenquelle ChurchTools
artifacts/<domain-uuid>-<inhalts-hash>/      Webroot dieser Domain
blobs/<domain-uuid>/<präfix>/<sha256>        schreibgeschützte Dateien dieser Domain
domains/<domain-uuid>/revisions/<rev-uuid>   Verweis auf den Artefakt-Ordner
domains/<domain-uuid>/live                   Live-Zeiger, maßgeblicher Live-Stand
.staging/                                    private Zwischenablage laufender Uploads
```

Die Auslieferung zeigt pro Domain auf `domains/<domain-uuid>/live`. Die Zuordnung Hostname zu UUID erzeugt die Caddy-Konfiguration aus der Datenbank. Revisionen werden nie automatisch gelöscht, auch ersetzte nicht. Nur ältere [Originalarchive von Hugo-Projekten](hugo.md#aufbewahrung) entfernt StaticHub.

### Deduplizierung

StaticHub speichert identische Dateien als Hardlinks im selben Release-Volume. Nur Revisionen derselben Domain-UUID teilen Daten, auch wenn zwei Websites vollständig identisch sind. Die UUID bleibt bei Umbenennung der Domain erhalten. Beim Entpacken berechnet StaticHub SHA-256. Vor der Wiederverwendung einer Datei prüft es Typ, Schreibschutz, Länge und SHA-256. Bereits vorhandene Webroots werden gegen die Dateiliste und die Prüfsummen des Uploads geprüft. Bei Abweichungen bricht das Deployment ab. Am Hardlink-Limit des Dateisystems bleibt eine eigenständige Kopie bestehen.

Dateien im Release-Volume niemals von Hand bearbeiten. Eine Änderung am gemeinsamen Inode würde mehrere historische Stände derselben Domain betreffen. Für Änderungen immer ein neues Archiv hochladen. Der Platz für Upload und Entpacken wird weiterhin benötigt. Das Volume muss Hardlinks und atomare Umbenennungen unterstützen.

## Änderungen ohne neue Dateien

Unter [Funktionen → Konfiguration übernehmen](funktionen.md#konfiguration-ohne-upload-ubernehmen) kannst du Endpunkte und Zustellprofile ohne erneuten Upload aktualisieren. Die Historie kennzeichnet diese Revisionen als **Funktionskonfiguration**. Sie verweisen auf dieselben Dateien wie ihre Ausgangsrevision. Templates werden dabei nicht neu gerendert und Datenquellen nicht erneut abgerufen.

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
