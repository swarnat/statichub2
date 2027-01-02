# Hugo-Projekte von StaticHub bauen lassen

Normalerweise baut die CI deine Website und lädt fertige Dateien hoch. Alternativ lädst du das **Hugo-Projekt selbst** hoch und StaticHub baut es. Das lohnt sich in zwei Fällen:

- Die Website zeigt Daten aus einer [Datenquelle](datenquellen.md). StaticHub baut nach jeder Änderung neu, ohne dass eine CI laufen muss.
- Inhalte laufen zu einem Datum ab (`expiryDate`) oder erscheinen erst später (`publishDate`). StaticHub baut jede Nacht neu.

Für andere Generatoren bleibt es beim Upload der fertigen Website.

## Voraussetzungen

- Standardvariante mit dem [Profil](setup.md#dienste-auswahlen) `hugo`. Slim baut keine Hugo-Projekte.
- Das Projekt baut mit **Hugo Extended 0.152.2** ohne Netzwerk. Themes müssen im Archiv enthalten sein. Hugo-Module, npm und externe Programme wie Dart Sass oder PostCSS stehen nicht zur Verfügung.

## Einrichten

1. Lege `.statichub/hugo.json` im [Projektordner](deployment.md#projektdateien-in-statichub) an. Die Hugo-Konfiguration bleibt im Stamm. Ohne Datenquellen genügt dieser Inhalt:

    ```json
    --8<-- "hugo-site/.statichub/hugo.json"
    ```

2. Lade in der CI das **Projekt** statt des Ordners `public/` hoch. Git-Submodule vorher laden, siehe [Beispiel für die CI](#beispiel-fur-github-actions).
3. Prüfe nach dem Upload die Website. Veröffentlicht wird nur die Ausgabe von Hugo. `/hugo.yaml` und `/.statichub/hugo.json` müssen 404 liefern.

Ein vollständiges kleines Projekt liegt unter [examples/hugo-site](https://github.com/swarnat/statichub2/tree/main/examples/hugo-site).

StaticHub ruft Hugo mit `--gc` auf. Weitere Optionen gehören in die Hugo-Konfiguration, zum Beispiel `minify.minifyOutput: true` statt `--minify`. Setze dort auch `timeZone: Europe/Berlin`, sonst rechnet Hugo Ablaufdaten in UTC.

Aus dem Archiv lässt StaticHub nur versteckte Dateien und Ordner im Stamm (etwa `.git` und `.github`), Git-Daten von Themes und den alten Ordner `public/` weg. Alles andere erhält Hugo unverändert. `.statichub/hugo.json` und `.statichub/templates.json` schließen sich aus.

## Datenquellen einbinden

`sources` ordnet jeder Quelle eine Definition im Projekt zu:

```json
{
  "version": 1,
  "sources": { "termine": ".statichub/sources/termine.json" }
}
```

Die Definition hat dasselbe Format wie bei [Template-Projekten](datenquellen.md#dateien-im-website-repository), auch Freigabe, Abrufintervall und Fehlerverhalten sind gleich. StaticHub schreibt das Ergebnis vor dem Bau nach `data/termine.json`. Im Layout steht es unter `.Site.Data.termine`. Eine Datei gleichen Namens im Projekt dient als Beispiel für den lokalen Bau und wird ersetzt. Namen bestehen aus Buchstaben, Ziffern und Unterstrichen.

Für Termine und Beiträge aus ChurchTools gibt es einen eigenen Quelltyp, siehe [ChurchTools](churchtools.md). Er schreibt mehrere Dateien und Bilder.

## Täglicher Neubau

Solange ein Hugo-Projekt live ist, baut StaticHub es jede Nacht kurz nach Mitternacht (Zeitzone Europe/Berlin) erneut, mit demselben Archiv und den zuletzt veröffentlichten Daten. Ist die Ausgabe gleich, passiert nichts. Andernfalls entsteht eine neue Revision. Im Freigabemodus gilt dafür dieselbe Regel wie bei [Datenänderungen](datenquellen.md#aktualisierungen-kontrollieren), ein offener Entwurf behält Vorrang.

Nach einem Rollback auf einen Stand mit Datenquellen ruht auch der tägliche Neubau, bis du unter **Datenquellen** die Option **Aktualisierungen fortsetzen** wählst.

Gibt ein Layout die aktuelle Uhrzeit aus, unterscheidet sich die Ausgabe immer und es entsteht täglich eine Revision. Verwende höchstens das Datum oder das Jahr.

Bei einem Fehler bleibt die Website unverändert. Die Domain zeigt die Ursache unter **Revisionen**, StaticHub versucht es stündlich erneut.

## Bauzeit und Bilder

Bilder zu verkleinern dauert am längsten. Hugo legt fertige Bilder in `resources/` ab. StaticHub behält diesen Ordner je Domain, sodass spätere Bauten nur neue Bilder berechnen. Baue das Projekt in der CI einmal und lade `resources/` mit hoch, wenn es viele Bilder hat. Sonst kann der erste Bau das Zeitlimit überschreiten.

| Grenze | Wert |
|---|---|
| Bauzeit | 5 Minuten |
| Projekt und Ausgabe | je 300 MiB, 20.000 Dateien, 100 MiB je Datei |
| Archiv | wie bei [jedem Upload](deployment.md#archivprufung) |

Hugo-Projekte haben eine eigene Warteschlange und bauen nacheinander. Uploads anderer Domains warten nicht darauf.

## Beispiel für GitHub Actions

Der Deploy-Job aus [GitHub Actions](ci.md#github-actions) bleibt gleich. Ersetze den Build-Job durch diesen. Der Bau in der CI prüft das Projekt vorab und füllt `resources/`.

```yaml
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
          submodules: recursive
      - name: Hugo installieren
        run: |
          curl -fsSLo hugo.deb https://github.com/gohugoio/hugo/releases/download/v0.152.2/hugo_extended_0.152.2_linux-amd64.deb
          sudo dpkg -i hugo.deb && rm hugo.deb
      - run: |
          hugo --gc
          rsync -a --include='/.statichub/' --exclude='/.*' --exclude='.git' --exclude='/public/' ./ "$RUNNER_TEMP/website/"
          test -f "$RUNNER_TEMP/website/.statichub/hugo.json"
      - uses: actions/upload-artifact@v7
        with:
          name: website
          path: ${{ runner.temp }}/website/
          include-hidden-files: true
          if-no-files-found: error
          retention-days: 1
```

Prüfe im Deploy-Job nach dem Download mit `test -f webroot/.statichub/hugo.json`, dass das Manifest vorhanden ist. Bei einem bisherigen Projekt passe beide Prüfungen an den alten Dateinamen an. Der Beispieljob nimmt nur den versteckten Stammordner `.statichub/` mit.

Das Archiv enthält die Quellen der Website und bleibt auf dem Server privat. Zugangsdaten gehören trotzdem nicht hinein.

## Aufbewahrung

StaticHub behält von Hugo-Projekten die Originalarchive der letzten fünf unterschiedlichen Uploads je Domain und zusätzlich die des Live-Stands und des Entwurfs. Ältere werden entfernt. Die veröffentlichten Seiten aller Revisionen bleiben erhalten, ein Rollback funktioniert weiterhin. Nur neu bauen lässt sich eine so alte Revision nicht mehr, bis du das Projekt erneut hochlädst.

## Fehler beheben

| Meldung | Lösung |
|---|---|
| Diese Installation baut keine Hugo-Projekte | Profil `hugo` in `COMPOSE_PROFILES` ergänzen und `docker compose up -d` ausführen |
| Hugo lehnt das Projekt ab | Die Meldung nennt den Grund von Hugo. Die vollständige Ausgabe zeigt `docker compose logs --tail 100 hugo`. Häufig fehlt ein Theme, weil Submodule nicht geladen wurden |
| Nach 300 Sekunden abgebrochen | `resources/` mit hochladen oder beim Dienst `hugo` in der Compose-Datei `cpus` erhöhen |
| Vom System beendet | `mem_limit` des Dienstes `hugo` erhöhen |
| Dienst nicht erreichbar | `docker compose ps hugo hugo-worker` prüfen |
| StaticHub baut jetzt anders mit Hugo | Ein Update hat Hugo oder den Ablauf geändert. Projekt erneut hochladen |
| Auftrag bleibt in der Warteschlange | `docker compose logs --tail 100 hugo-worker` prüfen |
