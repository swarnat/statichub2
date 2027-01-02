# Templates beim Deployment

Eine gemeinsame Kopfzeile lässt sich auf mehreren Seiten verwenden. Ändere die Kopfzeile einmal und lade das vollständige Projekt neu hoch. StaticHub erzeugt beim Deployment fertige HTML-Dateien. Besucher erhalten bei jedem Aufruf dieselben Dateien, unabhängig von Cookies, Uhrzeit und Anfrage.

**Standardmäßig bleibt jede Datei unverändert.** Das Manifest `.statichub/templates.json` aktiviert den Renderer. Für bisherige Namen siehe [Umstellung](deployment.md#projektdateien-in-statichub). Ohne Manifest liefert StaticHub auch `{{...}}` wörtlich aus. Dann sind auch Verzeichnisse wie `_data/` öffentlich. Entferne das Manifest daher nie aus einem Quellarchiv, das private Dateien enthält.

## Vollständiges Beispiel

Lege die folgenden sechs Dateien in einem leeren Ordner an. Im Repository findest du denselben getesteten Ordner unter `examples/template-site/`.

**`.statichub/templates.json`** bestimmt die Ausgabepfade und die Daten der einzelnen Seiten.

```json
--8<-- ".statichub/templates.json"
```

**`_data/site.json`** enthält gemeinsame Daten.

```json
--8<-- "_data/site.json"
```

**`_includes/header.html`** wird in beide Seiten eingefügt.

```html
--8<-- "_includes/header.html"
```

**`_pages/index.html`** erzeugt die Startseite.

```html
--8<-- "_pages/index.html"
```

**`_pages/kontakt/index.html`** erzeugt die Kontaktseite.

```html
--8<-- "_pages/kontakt/index.html"
```

**`public/site.css`** wird als `/site.css` unverändert ausgeliefert.

```css
--8<-- "public/site.css"
```

Im Beispielordner kannst du das Archiv so erstellen und an eine **Testdomain** senden. Ersetze den API-Host und hinterlege `STATICHUB_TOKEN` ausschließlich als geschütztes CI-Secret.

```bash
set -eo pipefail
set +x
tar -czf ../site.tar.gz .statichub _pages _includes _data public
printf 'Authorization: Bearer %s\n' "$STATICHUB_TOKEN" |
  curl -q --fail-with-body --header @- -H 'Content-Type: application/octet-stream' \
    --data-binary @../site.tar.gz https://api.example.com/api/v1/deployments/
```

Bei HTTP 202 [Jobstatus abfragen](deployment.md#antworten) und auf `completed` warten. Öffne im Freigabemodus die geschützte Vorschau. Auf `/` stehen zwei Öffnungszeiten, auf `/kontakt/` die Adresse und auf beiden Seiten „Rad & Tat“. Die Links verwenden die Ausgabe-URLs. `/_includes/header.html` und `/_data/site.json` müssen 404 liefern.

Für externe Termine und automatische Aktualisierung verwende [Manifest v2 mit Datenquellen](datenquellen.md). Die nachfolgende Syntax und die KI-Kopiervorlage beschreiben Version 1.

## Vertrag für Version 1

Das Manifest ist ein UTF-8-JSON-Objekt mit genau zwei Feldern. `version` hat den Zahlenwert `1`. `pages` enthält 1 bis 128 Einträge. Jeder Schlüssel ist ein relativer Ausgabepfad mit Endung `.html`. Der Wert ist ein JSON-Objekt für `.Page`, gegebenenfalls `{}`. Zu jedem Pfad gehört die Datei gleichen Namens unter `_pages/`. Die Pflichtdatei `_data/site.json` ist ein JSON-Objekt für `.Site`. Doppelte Schlüssel sind unzulässig. Verwende Zeichenketten für lange Kennungen, da JSON-Zahlen als Gleitkommazahlen eingelesen werden.

Nur die angegebenen Seiten und die Dateien im optionalen Ordner `public/` gelangen in die Ausgabe. Kein Asset darf einen Seitenpfad belegen. Im Webroot sind `_pages`, `_includes`, `_data`, `.statichub` und `statichub.templates.json` reserviert. Lege ausschließlich öffentliche Dateien in `public/` ab. Sonstige Quellen bleiben im Originalarchiv. Der Renderer liest nur angegebene Seiten, deren Includes und die beiden JSON-Dateien.

| Ausdruck | Wirkung |
|---|---|
| `{{.Site.name}}`, `{{.Page.title}}` | Schlüssel mit passender Großschreibung lesen. Verwende für den Punktzugriff Bezeichner wie `showHours`. |
| `{{$titel := .Page.title}}{{$titel}}` | Lokale Variable anlegen und ausgeben. Mit `=` kann eine vorhandene Variable neu gesetzt werden. |
| `{{if .Page.showHours}}offen{{else}}geschlossen{{end}}` | Leere Werte, null, false und 0 sind falsch. Auch in Bedingungen müssen gelesene Schlüssel vorhanden sein. |
| `{{range $i, $v := .Site.hours}}{{$v}}{{else}}Keine Termine{{end}}` | Über Listen, Objekte oder ganzzahlige Literale iterieren. `.` steht für den aktuellen Wert, `$` für die Seitenwurzel. |
| `{{include "_includes/header.html"}}` | Literalen Pfad vom Archivstamm aus laden. Auch verschachtelt und in Schleifen erhält das Include die Seitenwurzel mit Site und Page. Lokale Variablen werden nicht vererbt. |

Es gilt eine Teilmenge von Go `html/template`. Einfache Werte sind Punktzugriffe, Variablen, Zeichenketten, Zahlen und Wahrheitswerte. Go-Kommentare `{{/* … */}}` und Leerraumtrimmung sind möglich. Keine Funktionsbibliothek, Pipelines, dynamischen Includes, `with`, `define`, `block` oder direkten `template`-Aufrufe verwenden. Includes sind eigenständige Aktionen. Pfade verwenden `/`, höchstens 31 Komponenten und 1.000 UTF-8-Bytes. Absolute Pfade, leere Komponenten, `.`, `..`, Doppelpunkt, Backslash und Links sind verboten. Includes müssen unter `_includes/` liegen und auf `.html` enden.

## Sicherheit, Grenzen und Fehler

Der Renderer für Manifest v1 behandelt Daten als Werte. Er berücksichtigt beim Einfügen den umgebenden HTML-, Attribut-, URL- oder JavaScript-Kontext, auch über Includes hinweg. Ein gefährliches URL-Schema kann als `#ZgotmplZ` erscheinen. Fest geschriebener HTML- und JavaScript-Code bleibt wirksam. Prüfe hochgeladene Vorlagen wie jede andere Website. Private Daten können durch Ausdrücke sichtbar werden. Lade niemals Secrets hoch.

Der Worker startet das Programm ohne geerbte Umgebung oder offene Anwendungsdeskriptoren. `GOMAXPROCS=2` und `MALLOC_ARENA_MAX=1` begrenzen Parallelität und Speicherarenen. Vor dem Lesen setzt es unter Linux einen seccomp-Filter auf allen Threads. Socket- und Netzwerkaufrufe sowie der Start weiterer Programme sind gesperrt. Schlägt die Einrichtung fehl, bricht das Deployment ab. Die Zugriffe auf Vorlagen und Ausgabedateien sind mit Go `os.Root` an die privaten Eingabe- und Ausgabeordner gebunden. Der Filter erzwingt keine Pfadrechte auf Betriebssystemebene. Der Prozess läuft mit der Worker-UID im selben Container und hat keine eigene vollständige Dateisystem-Sandbox.

| Grenze | Wert je Rendering |
|---|---|
| Laufzeit | 5 Sekunden für den gesamten Kindprozess |
| Adressraum | 1.536 MiB, Go-Speicherziel 128 MiB |
| JSON | Verschachtelung bis Tiefe 64 ab Wurzel 0 |
| Includes | maximal 8 Ebenen, keine Zyklen |
| Eingabe | 512 Lesevorgänge einschließlich JSON und wiederholter Includes, je 1 MiB, zusammen 8 MiB |
| Erzeugtes HTML | 4 MiB pro Seite, 32 MiB insgesamt |

Für Archiv und fertige Ausgabe einschließlich Assets gelten zusätzlich die [Deployment-Grenzen](deployment.md#archivprufung). Bei Syntaxfehlern, unbekannten Funktionen, fehlenden Includes, fehlenden gelesenen Schlüsseln, ungültigen Daten oder Grenzüberschreitung bleibt der aktive Draft oder Live-Stand erhalten. Der Job meldet die Fehlergruppe ohne Quellinhalte. Prüfe zuerst die beiden JSON-Dateien, dann die betroffene Seite und ihre Include-Kette. Teste geänderte Daten auch in bedingten Zweigen.

StaticHub speichert das unveränderte Originalarchiv privat unter `originals/<Domain-UUID ohne Bindestriche>/<Archiv-SHA-256>` im Release-Volume. Die Revision enthält den Fingerabdruck des Go-Programms und des Python-Ausgabeschritts sowie SHA-256-Werte für Manifest, `_data/site.json`, Archiv, entpackten Eingabebaum und öffentlichen Dateibaum. Die Manifestversion bleibt unabhängig von der Rendererfassung. Für den [Editorvergleich](editor.md#template-projekte) werden beide Git-Arbeitsstände separat gerendert. Identische Ausgaben können innerhalb einer Domain denselben Speicher nutzen. Vorschau, Review, Live-Schaltung und Rollback greifen auf dieselbe gespeicherte Ausgabe zu. Das [Backup](betrieb.md) umfasst auch die Originale.

## Kopiervorlage für einen KI-Harness

```text
Erhalte vorhandene Websites, URLs und wörtliche {{...}}. Aktiviere Templates
nur auf ausdrücklichen Wunsch. Nutze ausschließlich StaticHub v1 beim
Deployment. Setze keine Kompatibilität mit nativen Caddy-Templates voraus.
Erzeuge .statichub/templates.json mit version 1 und pages als
Objekt aus relativen .html-Pfaden und je einem JSON-Objekt für .Page.
Lege Quellen unter _pages/<Pfad>, gemeinsame Daten in _data/site.json
(.Site) und nur öffentliche Assets unter public/ ab. Übernimm bestehende
öffentliche Dateien vollständig und vermeide Kollisionen mit pages.
Nutze Punktzugriffe, lokale Variablen, if, range und statische Includes wie
{{include "_includes/header.html"}}. Kein fremder Code, keine externen
Abrufe, Secrets, Umgebungsvariablen, Request-Daten oder Escaping-Ausnahmen.
Prüfe alle Seiten, Links und gemeinsamen Änderungen in der erzeugten
Vorschau. Prüfe, dass Manifest, Daten und Quellen nicht erreichbar sind.
Bei Fehlern abbrechen. Niemals das Quellarchiv ohne Manifest ausliefern.
```
