# Zeitgesteuerte Datenquellen

Datenquellen erfordern das [Profil](setup.md#dienste-auswahlen) `funktionen` oder in Slim den Worker `functions`. Andernfalls pausieren geplante Abrufe und Uploads mit Datenquellen werden abgelehnt.

StaticHub kann etwa die nächsten Gottesdienste aus einer Kalender-API in HTML einfügen. Die fertigen Seiten liefert Caddy auch bei einem Ausfall der API aus. Die Seite braucht dafür kein JavaScript. Bei jedem Abruf liefert die API die kommenden Termine in der gewünschten Reihenfolge. Das Verstreichen der Uhrzeit allein löst keine Änderung aus. Ausnahme sind [Hugo-Projekte](hugo.md), die StaticHub zusätzlich jede Nacht baut. Dort gelten Einrichtung und Freigabe wie hier beschrieben, nur Manifest und Ablage der Daten unterscheiden sich.

Für ChurchTools gibt es in Hugo-Projekten die Quelle [`churchtools.v1`](churchtools.md) mit Anmeldung, Bildern und fester Aufbereitung. Diese Seite beschreibt `http.v1`.

## Eine Quelle einrichten

1. Kopiere das [Beispiel Gottesdienste](https://github.com/swarnat/statichub2/tree/main/examples/gottesdienste) in das Website-Repository. Ersetze den Beispielhost und passe Felder und Templates an die echte API an.
2. Lass den Plattform-Admin den Host in [der Docker-Konfiguration](setup.md) freigeben. Die [Netzwerkregeln](funktionen.md#ssrf-schutz) gelten auch hier. Hinterlege einen benötigten Bearer-Token unter **Funktionen → Secrets** für Produktion. Im Repository steht nur dessen Name, z. B. `"token_secret": "CALENDAR_TOKEN"`. Verwende keine Zugangsdaten in URL oder Parametern.
3. Lade das vollständige Projekt mit dem [Ordner `.statichub/`](deployment.md#projektdateien-in-statichub) hoch. Bei einer neuen Quelle stoppt der Auftrag vor dem ersten Abruf. Öffne **Datenquellen**, prüfe die vollständige Definition und wähle **Quelle freigeben**. Das erfordert das Recht „Funktionen konfigurieren“. Wiederhole den Upload. Jede geänderte Definition braucht eine eigene Freigabe.
4. Prüfe auf der Testdomain, ob die Startseite alle Termine zeigt und `/abend.html` nur die passenden Abendtermine. `/_data/site.json` und die Definition müssen 404 liefern. Ändere einen Termin in der Test-API und klicke **Jetzt aktualisieren**. Der Worker verarbeitet den Abruf im Hintergrund.

## Dateien im Website-Repository

Die Regeln für [Template-Projekte](templates.md) gelten weiter. Aktiviere Version 2 und ergänze `sources` in `.statichub/templates.json`.

```json
--8<-- "gottesdienste/.statichub/templates.json"
```

Die Datei `.statichub/sources/gottesdienste.json` legt den Abruf fest. Alle Pfade beziehen sich auf den Projektstamm. Verwende für die Dateinamen Buchstaben ohne Umlaute, Ziffern, Bindestrich oder Unterstrich und die Endung `.json`.

```json
--8<-- "gottesdienste/.statichub/sources/gottesdienste.json"
```

- Bis zu 16 Quellen. Namen beginnen mit einem Buchstaben oder Unterstrich, danach sind auch Ziffern erlaubt. Verwende ASCII und höchstens 64 Zeichen.
- `http.v1` verwendet HTTPS-GET, auch bei Weiterleitungen. `params` enthält feste Zeichenketten. `interval` akzeptiert ganze Minuten, Stunden oder Tage mit `m`, `h` oder `d` von fünf Minuten bis 30 Tage.
- `select` führt über durch Punkte getrennte Objektschlüssel zur Liste. Bei einer Liste als Wurzel entfällt es. Jeder Eintrag muss alle Namen aus `fields` enthalten. Verwende einfache Werte wie Text, Zahlen und Wahrheitswerte. Leere Listen sind zulässig.
- Die Antwort pro Quelle und der gesamte aufbereitete Datenkontext dürfen jeweils höchstens 1 MiB groß sein. Wähle ausschließlich Felder, die öffentlich erscheinen dürfen.
- Für den KI-Editor hinterlegst du unter `preview_file` eine lokale Beispielantwort im gleichen Format wie die API. So funktioniert der Vergleich ohne Produktionszugriff. Das Portal zeigt als Deployment-Draft das tatsächlich mit freigegebenen Daten gerenderte Artefakt.

```json
--8<-- "gottesdienste/.statichub/preview/gottesdienste.json"
```

## Filtern im Template

```html
--8<-- "gottesdienste/_pages/abend.html"
```

| Bedingung oder Ausdruck | Wirkung |
|---|---|
| `{{ if .isEvening }}` | Ja/Nein-Feld prüfen |
| `{{ if eq .type "Abend" }}` | Text exakt vergleichen, `ne` prüft Ungleichheit |
| `{{ if contains .title "Familie" }}` | Teiltext suchen |
| `{{ if containsIgnoreCase .title "familie" }}` | Groß- und Kleinschreibung ignorieren |
| `{{ if ge .hour 18 }}` | Zahlen vergleichen mit `lt`, `le`, `gt`, `ge`, `eq`, `ne` |
| `{{ if and .isEvening (not .cancelled) }}` | Boolesche Bedingungen verknüpfen, auch mit `or`. Alle verwendeten Felder in `fields` aufnehmen |
| `{{ len .Data.gottesdienste }}` | Einträge der Liste zählen |

Zahlen als JSON-Zahlen liefern. Fehlende Schlüssel und falsche Vergleichstypen stoppen die Veröffentlichung. Die Daten bleiben außerhalb des öffentlichen Dateibaums, soweit du sie nicht selbst im Template ausgibst.

## Aktualisierungen kontrollieren

Der Deployment-Worker prüft fällige Quellen der Live-Revision, bei Hugo-Projekten der Hugo-Worker. Er kombiniert die neuen Werte mit den letzten gültigen Werten der anderen Quellen. Nur geänderte Daten führen zum Rendern des gesamten Projekts. Nur eine geänderte Ausgabe erzeugt eine neue Revision.

Im Direktmodus geht diese Revision automatisch live. Im Freigabemodus entsteht normalerweise ein Draft. Ein vorhandener Draft behält Vorrang. Mit den Rechten für Funktionen und Freigabe kannst du **Reine Datenänderungen automatisch live schalten** aktivieren. Beim nächsten Abruf berücksichtigt StaticHub auch bereits als Draft gerenderte Daten, selbst wenn die API unverändert antwortet. Uploads und Änderungen über **Konfiguration übernehmen** bleiben freigabepflichtig. Prüfe einen bereits offenen Draft nach dem Wechsel der Vergleichsbasis erneut.

Unter **Datenquellen** siehst du die aufbereiteten Ergebnisse und die letzten 20 Abrufe. Bei einem Fehler bleibt die letzte Veröffentlichung erreichbar. Wiederholungen starten nach zwei Minuten, danach verdoppelt sich die Wartezeit bis höchstens eine Stunde. Prüfe Host-Freigabe, Secret, Feldnamen und Datentypen. Bei geänderter Rendererfassung das Projekt erneut deployen. Nach einem Rollback auf eine Datenrevision starten Abrufe erst mit **Aktualisierungen fortsetzen** wieder.
