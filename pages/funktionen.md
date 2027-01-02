# Dynamische Funktionen

Aktiviere im [Setup](setup.md#dienste-auswahlen) das Profil `funktionen` oder in Slim den Worker `functions`. Bei deaktivierten Funktionen bleiben die Einstellungen gespeichert. Neue Uploads enthalten dann keine Endpunkte. Entwürfe mit Endpunkten benötigen zur Freigabe eine erneute Aktivierung oder einen neuen Upload. Nach dem Einschalten die Konfiguration der Live-Revision prüfen und bei Bedarf übernehmen.

Für regelmäßige Abrufe mit statischer HTML-Ausgabe verwende [Datenquellen](datenquellen.md). Sie nutzen dieselbe Host-Freigabe und denselben Secret-Speicher.

Statische Websites brauchen manchmal ein Kontaktformular oder einen Preis aus einer fremden Quelle. StaticHub stellt dafür **Endpunkte unter `/api/`** bereit. Jeder Endpunkt gehört zu einem **Funktionstyp** mit fester Version.

| Funktionstyp | Aufgabe | Ausführung |
|---|---|---|
| `send_mail.v1` | Formular (HTML oder JSON) per E-Mail zustellen | im Hintergrund |
| `http_read.v1` | Ein freigegebenes Ziel lesen und nur vereinbarte Felder zurückgeben | direkt |

Die Konfiguration pflegen Mitglieder mit dem Recht **Funktionen konfigurieren** im Portal unter **Funktionen**. Die CI-Identität (Deploy-Token) kann nichts davon ändern.

## Endpunkt einrichten

1. Für Formular-Mails zuerst unter **Einrichtung → Zustellprofile** Absender und Empfänger speichern. Für einen geschützten HTTP-Abruf unter **Secrets** ein Produktions-Secret anlegen.
2. **E-Mail senden** oder **Daten von einem Ziel lesen** wählen. Der Assistent legt die Methode fest. Feldnamen mit Kommas trennen. Bei Formularen müssen Pflichtfelder und Antwortadresse in der Liste der erlaubten Felder stehen.
3. Zugriff und Limits prüfen und speichern. Den angezeigten Pfad `/api/<UUID>` in die Website übernehmen, etwa als `action` des Formulars. Die UUID ersetzt keine Zugriffskontrolle.
4. Bei geänderten Website-Dateien die Website hochladen. Bei reinen Konfigurationsänderungen **Konfiguration übernehmen** wählen. **Bearbeiten** behält den Pfad bei, auch für frühere Endpunkte. Der optionale YAML-Import verwendet weiterhin explizite Pfade und aktualisiert passende Kombinationen aus Methode und Pfad.

Die JSON-Beispiele unten zeigen die gespeicherte Struktur. Im Assistenten genügen einzelne Angaben. Nur eine optionale feste HTTP-Vorschauantwort wird als JSON-Objekt eingegeben.

## Konfiguration ohne Upload übernehmen

Du hast die falsche Empfängeradresse hinterlegt? Speichere unter **Funktionen → Zustellprofile** das korrigierte Profil unter seinem bisherigen Namen. Prüfe oben die Liste der geänderten Endpunkte und Profile. **Konfiguration übernehmen** fasst alle ausstehenden Änderungen in einer neuen Revision zusammen. Die Website-Dateien bleiben unverändert. Dafür brauchst du weder einen Git-Push noch eine CI-Pipeline.

- **Direktmodus** – Die neue Revision verwendet die Dateien des Live-Stands und geht sofort live. Dafür brauchst du zusätzlich zum Funktionsrecht das Freigaberecht.
- **Freigabemodus** – Die neue Revision übernimmt die Dateien des aktiven Entwurfs. Wenn es keinen Entwurf gibt, verwendet sie die Live-Dateien. Der neue Entwurf durchläuft die reguläre Prüfung und Freigabe. Die Vorschauzugänge bleiben gleich. Die Live-Website bleibt bis zur Freigabe unverändert.

Der Knopf erscheint bei ausstehenden Änderungen, wenn es bereits eine Ausgangsrevision gibt und du die nötigen Rechte hast. Der erste Upload übernimmt die gespeicherten Einstellungen automatisch. Hat sich der angezeigte Stand inzwischen geändert, prüfe die aktuelle Liste erneut. Fehlende Zustellprofile oder nicht verfügbare Secrets und SMTP-Provider für aktive Endpunkte musst du vor dem Übernehmen korrigieren.

## Konfiguration gehört zur Revision

Jede Revision hält ihre Endpunkte und Zustellprofile fest. Ein Rollback stellt die damaligen Dateien und die zugehörige Funktionskonfiguration gemeinsam wieder her. Die zuletzt im Portal gespeicherten Einstellungen bleiben zum Bearbeiten erhalten. Beim nächsten Upload werden sie wieder übernommen.

Secret-Werte und SMTP-Zugangsdaten liegen außerhalb der Revision. Änderungen an bestehenden Zugangsdaten wirken sofort. Bereits eingereihte E-Mails behalten die beim Aufruf festgelegten Empfänger und Absender.

Fehlen einer Revision heute Voraussetzungen (gelöschtes oder deaktiviertes Secret, fehlendes Zustellprofil, nicht mehr vorhandener Funktionstyp), lehnt der Rollback ab und nennt die Gründe. Mit „Fehlende Voraussetzungen ignorieren“ (Portal) oder `--allow-missing` (Kommandozeile) wird er trotzdem ausgeführt. Dasselbe gilt vor der Freigabe eines Drafts.

## Gemeinsame Prüfungen jedes Aufrufs

1. Endpunkt und Methode (`404`, `405` mit `Allow`)
2. Funktionstyp verfügbar (`503`)
3. Größe der Anfrage (`413`)
4. Zugriffsregel: *nur von der eigenen Website* (Origin oder Referer muss zur Domain passen, `403`) oder *öffentlich*
5. Rate-Limit je Besucher und Endpunkt (`429`, `Retry-After`). IPv6-Besucher zählen je Anschluss (/64-Netz)
6. Eingabeschema, unbekannte Felder werden abgelehnt (`422`)
7. Ausführung, Audit-Eintrag mit Ergebnis (ohne Eingabedaten und ohne Secrets)

Aufrufe unbekannter Endpunkte stehen nicht im Audit, abgewiesene Aufrufe über dem Rate-Limit nur einmal je Zeitfenster. So füllen Scanner nicht die Datenbank.

Absender, Empfänger und Ziel stehen **nie** im Request, sondern in Zustellprofil und Endpunktkonfiguration.

## SMTP-Provider je Domain

Unter **Einrichtung → SMTP-Provider** einen Namen vergeben und öffentlichen Servernamen, Port, Benutzername und Passwort eintragen. Der Worker verwendet STARTTLS auf 587 oder direktes TLS auf 465, prüft das Zertifikat und meldet sich erst nach der Verschlüsselung an. Für die Anmeldung druckbare ASCII-Zeichen verwenden. Interne Adressen sind gesperrt.

Unter **Zustellprofile** den Provider auswählen, eine beim Anbieter freigeschaltete Absenderadresse und die Empfänger eintragen. Ein bestehender Profilname aktualisiert das Profil. Die Zuordnung gilt ab der nächsten veröffentlichten Revision. Ohne Auswahl gilt der Standardserver aus der Umgebung. Für die Besucheradresse das Antwortfeld verwenden.

Die Verbindungseinstellungen werden mit `STATICHUB_SECRETS_KEY` verschlüsselt. Revisionen und Jobs enthalten nur die Provider-ID. Zur Rotation alle Angaben unter demselben Namen erneut speichern. Das aktiviert den Provider sofort, auch für wartende Aufträge und alte Revisionen. Ein YAML-Import behält die Providerzuordnung bestehender Profile bei. Für einen Wechsel mit der nächsten Revision einen neuen Namen vergeben und diesen im Zustellprofil auswählen. Deaktivieren sperrt den Versand sofort für künftige Verbindungsversuche. Bei einem gesperrten oder unlesbaren Provider scheitert die Zustellung ohne Ausweichen auf den Standardserver. In der Vorschau bleibt der Versand simuliert.

## E-Mail (`send_mail.v1`)

```json
{
  "profile": "kontakt",
  "subject": "Kontaktformular",
  "fields": ["name", "email", "message"],
  "required_fields": ["email", "message"],
  "reply_to_field": "email",
  "redirect_to": "/danke/"
}
```

Der Aufruf liefert `202` mit einer Ausführungs-ID, die Zustellung übernimmt der Worker (`manage.py run_function_worker`). HTML-Formulare (`application/x-www-form-urlencoded`, `Accept: text/html`) werden nach `redirect_to` weitergeleitet.

Zustände eines Mail-Jobs:

| Zustand | Bedeutung | Wiederholung |
|---|---|---|
| Wartet / Läuft | in Bearbeitung | – |
| Gesendet | der Mailserver hat die Nachricht angenommen | – |
| Eindeutig fehlgeschlagen | z. B. Empfänger abgelehnt (5xx) | nein |
| Ausgang unklar | Verbindung brach während der Übergabe ab, oder der Worker stürzte ab | **nie automatisch**, manuell prüfen |
| Simuliert | Vorschau, nichts versendet | – |

Vorübergehende Fehler **vor** der Übergabe (Verbindung, 4xx) werden bis `STATICHUB_FUNCTIONS_MAIL_MAX_ATTEMPTS` wiederholt. Eine `Idempotency-Key`-Kopfzeile verhindert Doppelversand bei Wiederholung durch den Client.

## Daten lesen (`http_read.v1`)

```json
{
  "url": "https://api.example.org/preise",
  "params": {"lang": "de"},
  "fields": ["preis"],
  "token_secret": "API_TOKEN",
  "timeout_seconds": 5,
  "max_bytes": 100000,
  "preview_response": {"preis": 0}
}
```

Der Host muss von Plattform-Admins freigegeben sein (`STATICHUB_HTTP_ALLOWED_HOSTS`). Nur die Felder aus `fields` werden zurückgegeben.

### SSRF-Schutz

- nur `http` und `https` auf Standardports, keine Zugangsdaten in der URL
- nur freigegebene Hostnamen, DNS-Antworten müssen **alle** öffentlich sein (kein Loopback, privat, Link-Local, Multicast)
- die Verbindung geht an die geprüfte Adresse, es gibt kein zweites Auflösen
- jede Weiterleitung wird erneut geprüft (höchstens 2). Nach HTTPS bleibt HTTPS verpflichtend. `Authorization` und Cookies werden nie an einen anderen Host weitergegeben
- Zeitlimit und Antwortgröße sind begrenzt

`STATICHUB_HTTP_ALLOW_PRIVATE` hebt das Adressverbot auf. Es ist **nur für lokale Entwicklung und Tests** gedacht und darf in Produktion nicht gesetzt sein.

## Secrets

Secrets gelten **pro Domain und Umgebung** (Produktion, Vorschau). Sie werden mit Fernet verschlüsselt. Der Schlüssel `STATICHUB_SECRETS_KEY` liegt nur in der Laufzeitumgebung, getrennt von Datenbank und Repository.

```bash
uv run python -c "from apps.functions.crypto import generate_key; print(generate_key())"
```

- Werte werden nie angezeigt, protokolliert oder in Fehlern genannt.
- Eine Funktion kann nur Secrets lesen, die ihre Konfiguration ausdrücklich nennt.
- Fehlt ein Secret, ist es deaktiviert oder nicht entschlüsselbar (falscher Schlüssel), antwortet der Endpunkt mit `503` und dem Code `secret_missing`, `secret_disabled` oder `secret_unreadable`.
- **Schlüsselverlust macht alle Secrets unbrauchbar.** Der Schlüssel gehört in die Sicherung (siehe Betrieb).

## Vorschau

In der Draft-Vorschau gelten die Konfiguration des Drafts und die Umgebung „Vorschau“. Die [Vorschauadresse des Live-Stands](freigabe.md#live-stand-ansehen) verwendet die Konfiguration der Live-Revision, ebenfalls in der Umgebung „Vorschau“. Es passiert nichts Schreibendes in Produktion:

| Funktionstyp | Verhalten in der Vorschau |
|---|---|
| `send_mail.v1` | Simulation: Nachricht wird gespeichert und angezeigt, nie versendet |
| `http_read.v1` | feste Antwort (`preview_response`) oder freigegebener Testdienst (`preview_url`), nie mit dem Produktions-Token |

## routes.yaml (optional)

Statt im Portal zu klicken, kann ein Mensch mit dem Recht „Funktionen konfigurieren“ eine `routes.yaml` unter **Funktionen → routes.yaml importieren** einfügen. Der Import validiert alles zuerst und übernimmt es ganz oder gar nicht. Secrets sind nicht importierbar. Eine `routes.yaml` im Deploy-Archiv wird **ignoriert**.

```yaml
version: 1
profiles:
  kontakt:
    sender: noreply@example.net
    recipients: [info@example.net]
endpoints:
  - path: /api/contact
    method: POST
    function: send_mail.v1
    rate_limit_per_minute: 5
    config:
      profile: kontakt
      subject: Kontaktformular
      fields: [name, email, message]
      required_fields: [email, message]
      reply_to_field: email
```

## Betrieb

| Variable | Bedeutung |
|---|---|
| `STATICHUB_SECRETS_KEY` | Fernet-Schlüssel für Secrets |
| `STATICHUB_SMTP_HOST`, `STATICHUB_SMTP_PORT`, `STATICHUB_SMTP_TIMEOUT` | Mailserver des Workers (Compose: aus `.env`; lokal in der Entwicklung: Mailpit auf 1025) |
| `STATICHUB_HTTP_ALLOWED_HOSTS` | freigegebene Ziele für `http_read.v1` |
| `STATICHUB_FUNCTIONS_RATE_LIMIT`, `..._MAX_BODY_BYTES` | Standardwerte |
| `STATICHUB_FUNCTIONS_MAIL_MAX_ATTEMPTS` | Versuche bei vorübergehenden Fehlern |
| `STATICHUB_FUNCTIONS_JOB_STALE_SECONDS` | ab wann ein hängender Job als „Ausgang unklar“ gilt |

Der Worker läuft als eigener Dienst: `uv run python manage.py run_function_worker`.

Caddy leitet `/api/*` jeder Produktions-Domain an Django weiter, schreibt dabei Domain und internes Token selbst in die Kopfzeilen (Angaben des Besuchers werden überschrieben) und nimmt die Revision aus demselben Live-Zeiger wie die statischen Dateien.

Über [Auslieferungsknoten](knoten.md#formulare-bei-einem-ausfall) nehmen E-Mail-Formulare auch bei einem Ausfall dieses Servers Eingaben an. Sie erscheinen nach seiner Rückkehr im Protokoll mit dem Zeitpunkt der Annahme.

## Aufbewahrung

Aufrufprotokolle enthalten keine Eingaben. **Mail-Jobs enthalten die Formulareingaben** (personenbezogene Daten). `manage.py purge_function_logs --days 30` löscht Protokolle und erledigte Mail-Jobs (gesendet, fehlgeschlagen, simuliert) nach der Frist. Wartende, laufende und „Ausgang unklar“-Jobs bleiben, bis sich jemand darum gekümmert hat. Der Container `purge` führt das täglich aus.

## Verschlüsselte Verbindung zum Mailserver

Setze `STATICHUB_SMTP_STARTTLS=true` für jeden Mailserver außerhalb der StaticHub-Container (Port 587). Unterstützt der Server STARTTLS nicht, wird **nichts** im Klartext gesendet: der Job gilt als vorübergehend fehlgeschlagen und wird wiederholt. Ohne die Einstellung (Standard `false`) läuft die Verbindung unverschlüsselt. Das ist nur für lokale Testserver wie Mailpit gedacht.
