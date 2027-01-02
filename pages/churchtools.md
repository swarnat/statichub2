# ChurchTools als Datenquelle

Die Quelle `churchtools.v1` holt Termine, Beiträge und Bilder aus ChurchTools in ein [Hugo-Projekt](hugo.md). StaticHub baut die Website nach jeder Änderung neu. Besucher sprechen nie mit ChurchTools, und bei einem Ausfall bleibt die letzte Fassung online.

!!! warning "Alles aus dieser Quelle wird öffentlich"
    Ohne weitere Angabe erscheint nur, was ChurchTools selbst öffentlich zeigt: öffentliche Kalender, Termine ohne die Markierung „intern“ und Beiträge öffentlicher Gruppen, die nicht nur für deren Mitglieder bestimmt sind. Das gilt auch, wenn das angemeldete Konto mehr sehen darf. Interne Inhalte erscheinen nur, wenn du ihre Nummer unter `internal` einträgst.

## Einrichten

1. Als Plattform-Admin die Profile `hugo` und `funktionen` aktivieren und den ChurchTools-Host in `STATICHUB_HTTP_ALLOWED_HOSTS` [freigeben](setup.md#dienste-auswahlen).
2. Das Projekt vorbereiten. Ein vollständiges Beispiel mit Terminliste und eigener Seite je Beitrag liegt unter [examples/churchtools](https://github.com/swarnat/statichub2/tree/main/examples/churchtools).
3. Nur für interne Inhalte: Unter **Funktionen → Secrets** das Token für **Produktion** anlegen. Verwende ein eigenes ChurchTools-Konto, das nur die benötigten Kalender und Gruppen sieht.
4. Das Projekt hochladen. Der erste Upload stoppt mit Absicht. Unter **Datenquellen** die Definition prüfen, **Quelle freigeben** und den Upload wiederholen. Interne Kalender und Gruppen hebt das Portal dabei hervor.

## Definition

`.statichub/hugo.json` verweist auf `.statichub/sources/churchtools.json`. Beide Pfade beginnen im [Projektstamm](deployment.md#projektdateien-in-statichub).

```json
--8<-- "churchtools/.statichub/hugo.json"
```

```json
--8<-- "churchtools/.statichub/sources/churchtools.json"
```

| Angabe | Bedeutung |
|---|---|
| `url` | Adresse von ChurchTools, nur `https://` und Host |
| `interval` | Abstand der Abrufe, zum Beispiel `1h`, mindestens fünf Minuten |
| `auth` | Entfällt für rein öffentliche Inhalte. Sonst `{ "token_secret": "CHURCHTOOLS_TOKEN" }` oder `{ "username_secret": "…", "password_secret": "…" }`. Eingetragen werden nur die **Namen** der Secrets |
| `months` | Termine ab Beginn des laufenden Monats, 1 bis 24, Standard 4 |
| `posts` | Höchstzahl abgerufener Beiträge, 1 bis 100, Standard 50 |
| `internal` | `{ "calendars": [42], "groups": [5] }` veröffentlicht diese internen Kalender und Gruppen. Bei einer Gruppe erscheinen dann **alle** ihre Beiträge, auch die nur für Mitglieder. Erfordert `auth` |
| `calendars` | Je Kalendernummer `category`, `location` und `color` (Hex-Farbe). Ohne `category` gilt der Name des Kalenders |
| `lists` | Weitere Dateien mit ausgewählten Terminen. `title` sucht Teiltexte, `calendars` Nummern. Alle Regeln einer Liste gelten zusammen |
| `files` | Andere Dateinamen für `events` und `posts`. Standard sind `termine` und `neuigkeiten` |

Dateinamen bestehen aus Kleinbuchstaben, Ziffern und Bindestrichen.

## Ergebnis im Projekt

StaticHub schreibt vor dem Bau diese Dateien. Gleichnamige Beispieldaten im Repository werden ersetzt, andere bleiben unberührt. Leere Felder fehlen.

| Datei | Inhalt |
|---|---|
| `data/termine.json` | `events` mit `title`, `start`, `end`, `location`, `text`, `category`, `color`, `link`, `image` |
| `data/<liste>.json` | dieselben Felder für jede Liste |
| `data/neuigkeiten.json` | `posts` mit `slug`, `title`, `date`, `expires`, `text`, `images` |
| `assets/churchtools/` | Bilder mit bis zu 1.080 Pixeln Höhe. `image` und `images` nennen den Pfad für `resources.Get` |

- Uhrzeiten stehen in der Zeitzone Europe/Berlin als `2027-01-17 10:00`, ganztägige Termine nur als Datum. `date` und `expires` der Beiträge behalten ihre Zeitzone.
- Als Ort gilt `location` des Kalenders, sonst die Adresse des Termins, sonst ein Untertitel wie „im Gemeindezentrum“.
- Fehlt ein Bild oder ist es größer als 10 MiB, erscheint der Eintrag ohne Bild. Der nächste Abruf versucht es erneut.
- `slug` entsteht aus dem Titel. Haben zwei aktuelle Beiträge denselben Titel, erhält der neuere seine Nummer als Anhang. Fällt der ältere weg, entfällt der Anhang und die Adresse ändert sich. Eindeutige Titel vermeiden das.
- `expires` als `expiryDate` übernehmen, dann verschwindet ein Beitrag durch den [täglichen Neubau](hugo.md#taglicher-neubau).

Eine eigene Seite je Beitrag erzeugt diese Datei unter `content/neuigkeiten/_content.gotmpl`:

```go-html-template
--8<-- "churchtools/content/neuigkeiten/_content.gotmpl"
```

StaticHub entfernt HTML aus den Texten, entschärft Hugo-Kürzel und lässt nur Links mit `https:`, `http:`, `mailto:`, `tel:` oder `/` zu. Gib `text` als Markdown aus und verwende in Layouts weder `safeHTML` noch `safeURL` für diese Daten.

## Sicherheit und Speicherung

- Zugangsdaten und Sitzungs-Cookie gehen nur an den Host aus `url`. Eine Weiterleitung auf einen anderen Host bricht den Abruf ab.
- StaticHub speichert ausschließlich die oben genannten Felder. Personen und Rohantworten landen weder in Datenbank noch Log.
- Ist ein Eintrag unter `internal` für das Konto nicht sichtbar, scheitert der Abruf, statt Inhalte still wegzulassen.
- Lehnt ChurchTools die Anmeldung ab, versucht StaticHub es erst nach 24 Stunden wieder oder sobald du das Secret neu einträgst. Häufige Fehlversuche könnten das Konto sperren.
- Nicht mehr verwendete Bilder entfernt StaticHub nach 90 Tagen.

## Fehler beheben

Die Ursache steht unter **Datenquellen** in der Quelle und in `docker compose logs --tail 100 hugo-worker`.

| Meldung | Lösung |
|---|---|
| Der Host ist nicht freigegeben | Host in `STATICHUB_HTTP_ALLOWED_HOSTS` ergänzen und die Dienste neu starten |
| ChurchTools erkennt das Konto nicht | Token ist abgelaufen oder falsch. Ein neues eintragen |
| Anmeldung nicht abgeschlossen | Das Konto nutzt Zwei-Faktor-Anmeldung. `token_secret` verwenden |
| Interne Kalender fehlen | Nummer prüfen und dem Konto in ChurchTools das Leserecht geben |
| HTTP 404 auf `/api/groups/…` | Nummer unter `groups` prüfen, das Konto muss die Gruppe sehen |
| ChurchTools liefert unerwartete Daten | Die Schnittstelle antwortet anders als erwartet. Fehlertyp im Log nachsehen und melden |
| Datenquelle überschreitet das Limit | Die aufbereiteten Daten sind größer als 1 MiB. `months` oder `posts` verringern |
