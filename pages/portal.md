# Benutzerportal

Die [Dienstauswahl](setup.md#dienste-auswahlen) bestimmt, welche Bereiche und Rechte verfügbar sind. Ausgeblendete Rechte bleiben beim Speichern erhalten. Auch Plattform-Admins können deaktivierte Bereiche nicht über direkte Links aufrufen.

Unter **Datenquellen** verwaltest du mit dem Recht „Funktionen konfigurieren“ die [zeitgesteuerten Abrufe](datenquellen.md). Die automatische Live-Schaltung im Freigabemodus erfordert zusätzlich das Freigaberecht.

Das Portal ist die Oberfläche für Benutzer und Admins und funktioniert auch ohne Zugang zum Django-Admin. Es läuft auf dem Admin-Host unter `/`. Die Oberfläche arbeitet mit HTMX: Teilbereiche werden ohne Seitenwechsel aktualisiert, alle Aktionen funktionieren aber auch ohne JavaScript.

## Aufbau

Links steht die Seitenleiste. Oben führt sie zur Domainliste und für Plattform-Admins zum **Django-Admin** sowie, falls eingerichtet, zu den **Knoten**. Öffnest du eine Domain, erscheinen darunter ihre Bereiche, zum Beispiel **Revisionen**, **Vorschau und Freigabe**, **KI-Editor** und **Statistik**. Du siehst nur Bereiche, für die du Rechte hast. Auf schmalen Bildschirmen steht die Leiste oben und lässt sich seitlich wischen.

Ein hochgeladener Stand, der noch nicht live ist, heißt im Portal **Entwurf**. Andere Seiten dieser Dokumentation und die API nennen ihn **Draft**. Gemeint ist dasselbe.

## Anmeldung und Sichtbarkeit

Jeder Benutzer sieht nur Domains, an denen er Mitglied ist. Plattform-Admins (Superuser) sehen alle Domains. Fremde Domains liefern bewusst „nicht gefunden“, damit ihre Existenz nicht verraten wird.

Nach 10 falschen Passwörtern für dasselbe Konto von derselben Adresse pausiert die Anmeldung für 15 Minuten, im Portal wie im Django-Admin. Dasselbe gilt nach 50 Fehlversuchen einer öffentlichen Adresse über alle Konten. Von anderen Adressen bleibt die Anmeldung möglich. Gespeichert werden nur Hashwerte. Eine [Sperre kannst du sofort aufheben](betrieb.md#neustart).

## Rechte im Portal

| Bereich | Wer darf das |
|---|---|
| Domainliste und Revisionshistorie | jedes Mitglied der Domain |
| [Funktionskonfiguration ohne Upload übernehmen](funktionen.md#konfiguration-ohne-upload-ubernehmen) | Funktionsrecht, im Direktmodus zusätzlich Freigaberecht, oder Plattform-Admins |
| Revision live schalten (Rollback) | Mitglieder mit Recht „Release-Prüfung und Freigabe“ und Plattform-Admins |
| Domain anlegen, Einstellungen, Mitglieder, Deploy-Tokens | nur Plattform-Admins |

Alle Prüfungen laufen serverseitig am konkreten Objekt. Ein ausgeblendeter Knopf ist nie die einzige Sicherung.

## KI-Editor

Bei aktiviertem Editor und dem Recht **Website-Quellen bearbeiten** erscheint in der Seitenleiste **KI-Editor**. Fehlt die Seitenliste, muss ein Plattform-Admin den [Git-Lesezugriff prüfen](editor.md#git-lesezugriff-prufen).

Bei [Hugo-Projekten](editor.md#hugo-projekte) entspricht die ausgewählte URL der zugehörigen Inhaltsdatei. Prüfe nach der Bearbeitung den Quellvergleich und die erzeugten Seiten.

Wähle eine vorhandene Seite anhand ihres URL-Pfads, **Keine Einschränkung** für eine globale Änderung oder **Neue Unterseite** mit einem freien Pfad wie `/team/` und einem Titel. Das Formular zeigt nur die Felder, die zur Auswahl passen. Beschreibe die gewünschte Stelle und die Änderung. **Änderung mit KI vorbereiten** übernimmt alle Eingaben und startet sofort. Vorher zu speichern ist nicht nötig. **Für später speichern** merkt sich deinen Auftrag pro Domain, ohne die KI zu starten. Andere Mitglieder sehen ihn nicht. Eine Änderung in einem zweiten Browserfenster erfordert erneutes Laden. **Entwurf verwerfen** löscht nur diesen privaten Entwurf. Die aktive Vorschau und die Live-Website bleiben unverändert.

Bei [Template-Projekten](editor.md#template-projekte) wählst du eine vorhandene URL oder einen globalen Auftrag. Neue Seiten legt ihr in Git an. Prüfe bei gemeinsamen Vorlagen auch die Aufnahmen der weiteren betroffenen URLs.

Du kannst [Bilder und PDF-Dateien](editor.md#medien-in-auftragsentwurfen) mitgeben. Der Upload startet direkt nach der Auswahl im Hintergrund. Hat dein Admin [Uploadordner](editor.md#uploadordner-festlegen) festgelegt, wähle vorher die passende Ablage. Nach der Prüfung erscheinen Vorschau und Ablageort automatisch.

Bei aktiviertem Vision-Modell kannst du unter **Referenzbilder · nur als Vorlage** Screenshots oder Entwürfe mitgeben. Schreibe zum Beispiel „Übernimm den Aufbau aus Bild 1 und die Farben aus Bild 2“. Die KI erhält die Bilder bei jeder Bearbeitung. Sie werden [privat gespeichert](editor.md#private-referenzbilder) und gelangen nicht in die Website. Du kannst Vorlagen auch bei Rückfragen ergänzen oder entfernen. Die Nummerierung folgt der Reihenfolge der verbleibenden Bilder.

Ist ein Bildprofil mit freiem Kontingent eingerichtet, kannst du [ein Bild generieren lassen](editor.md#bilder-generieren). Bei aktiviertem Bildschalter kann die KI auch während der Bearbeitung selbstständig kostenpflichtige Bilder innerhalb des Kontingents anfordern.

Nach dem Start läuft die Bearbeitung im Hintergrund. Im Verlauf stehen Nachrichten der KI links in Weiß und deine rechts in Grün, beginnend mit deinem Auftrag. Antworten der KI erscheinen formatiert, etwa mit Listen, Tabellen und Codeblöcken. HTML in einer Antwort bleibt als Text sichtbar, Bilder werden nicht geladen. Beantworte Rückfragen. Die KI darf [alle Projektdateien](editor.md#was-die-ki-bearbeiten-darf) ändern und meldet sich nur, wenn eine Angabe fehlt oder das Theme angepasst werden müsste. Ist die KI mit deinem Auftrag durch, steht unter dem Dialog **Ich bin fertig** mit dem Stand der Browserprüfung. Darunter kannst du weitere Änderungen beauftragen. Prüfe anschließend den Abschnitt **Vorher und Nachher**. Der Vergleich zeigt Vorher und Nachher als Slider oder nebeneinander. **Geänderte Stelle** zeigt nur den Ausschnitt mit den Änderungen, **Ganze Seite** wieder die vollständige Aufnahme. Über **Weitere Änderung** kannst du Korrekturen anfordern. **Dialog und Vorschläge verwerfen** behält den Auftragsentwurf und seine Medien.

Öffne bei Interesse **KI-Protokoll**. Dort steht Schritt für Schritt, was die KI gelesen, gesucht und geändert hat, mit gekürzten Antworten. Das Portal aktualisiert die Einträge während der Bearbeitung. Unter **Details anzeigen** findest du die einzelnen Messwerte. Über den JSON-Download kannst du [das Protokoll](editor.md#ki-protokoll) sichern, bevor du den Dialog verwirfst.

Bei **Pausiert · Aufruflimit erreicht** ist der Arbeitsstand gespeichert. Mit **Fortsetzen** erlaubst du die angezeigte Anzahl weiterer Modellaufrufe. Das kann Kosten verursachen. Ist das [Sitzungslimit](editor.md#pausieren-und-fortsetzen) ausgeschöpft, kann ein Admin es anpassen. Sind Dateien geändert, kannst du auch **Bearbeitung beenden und Zwischenstand prüfen** wählen. Prüfe den möglicherweise unvollständigen Vorschlag vor der Freigabe. **Dialog und Vorschläge verwerfen** löscht auch den Zwischenstand.

Bei einer fehlgeschlagenen Bearbeitung wiederholt **Erneut versuchen** die letzte Eingabe. Dialog, Anhänge und gespeicherte Vorschläge bleiben erhalten. Bei einem Kontextfehler prüfe zuerst mit dem Admin die [Einstellungen des Textprofils](editor.md#bearbeitung-wiederholen). Weitere Aufrufe können Kosten verursachen.

Mit beiden Editorrechten klickst du nach der Prüfung auf **Änderungen übernehmen**, oben auf der Seite oder unter dem Vergleich. Mehr ist nicht nötig, ein Zugang zum Git-Anbieter auch nicht. Prüfe vorher alle Medien und Auswirkungen auf weitere Seiten. Das Portal zeigt den Fortschritt und meldet, sobald die Änderungen live sind oder als Entwurf zur Freigabe bereitliegen. Danach beginnst du mit **Neue Bearbeitung starten** den nächsten Auftrag. Meldungen und ihre Bedeutung stehen unter [Git-Übernahme](editor.md#git-ubernahme).

## Vorschau öffnen

Unter **Vorschau und Freigabe** findest du die Adressen für den Entwurf und den [Live-Stand](freigabe.md#live-stand-ansehen). Den Live-Stand kannst du dort auch ansehen, solange die Domain noch auf einen anderen Server zeigt.

Bei einem aktiven Entwurf zeigen **Revisionen** und **Vorschau und Freigabe** die [Vorschau-Zugangsdaten](freigabe.md#zugriffsschutz-der-vorschau) für Mitglieder mit Freigaberecht und Plattform-Admins. Das Passwort ist verdeckt: **Anzeigen** blendet es ein, **Kopieren** legt es in die Zwischenablage. Liegt ein [visueller Review](review.md) des Entwurfs vor, steht daneben die Aufnahme der Startseite. Externe Prüfer erhalten dieselbe Adresse mit eigenem, einzeln widerrufbarem Gastpasswort.

## Revisionen und Rollback

Die Revisionsliste zeigt pro Revision den Stand: **Live**, **Entwurf**, **früher live** oder **ersetzt**. Die Spalte **Differenz** nennt, wie viele Dateien mehr oder weniger als in der vorigen Revision enthalten sind. „Live schalten“ aktiviert eine früher veröffentlichte Revision ohne Neubau, nach Rückfrage. Unter **Ereignisse** stehen die letzten Vorgänge (Upload, Rollback, Wiederherstellung) mit Urheber.

## Deploy-Tokens

Unter „Deploy-Tokens“ erzeugen Plattform-Admins Tokens, rotieren und widerrufen sie. Der Token-Wert erscheint nur einmal direkt nach dem Erzeugen oder Rotieren und wird danach nie wieder angezeigt (die Antwort wird nicht gecacht). Beim Rotieren wird das alte Token sofort ungültig.

## Mitglieder und Einstellungen

Admins ordnen Benutzer einer Domain zu und vergeben die Rechte für Release-Prüfung und Freigabe, Statistik, Funktionskonfiguration sowie die [beiden Rechte für den KI-Editor](editor.md). In den Einstellungen wird zwischen Direkt- und Freigabemodus umgestellt.

Zeigt die Domain noch auf einen anderen Server, entferne dort oder schon beim Anlegen den Haken bei **HTTPS-Zertifikat anfordern**. Nach der DNS-Umstellung setzt du ihn wieder, siehe [Website vor der DNS-Umstellung aufbauen](caddy.md#website-vor-der-dns-umstellung-aufbauen).

### Live-Website mit Passwort schützen

Plattform-Admins schützen eine Live-Website unter **Einstellungen**:

1. Setze den Haken bei **Live-Website mit Passwort schützen**.
2. Lege **Benutzername** und **Passwort** fest. Im Namen sind Buchstaben ohne Umlaute, Ziffern und `. _ @ + -` erlaubt. Das Passwort wird nicht auf Länge oder Zeichenarten geprüft, mehr als 72 Zeichen sind nicht möglich (Umlaute zählen doppelt).
3. Speichere. Der Schutz gilt sofort für alle Seiten, Dateien, Formulare und Endpunkte der Domain. Im Kopf der Domain steht **Passwortschutz**.

Es gibt genau ein Zugangspaar je Domain. StaticHub speichert das Passwort nur als Hash und zeigt es nicht wieder an. Zum Ändern gibst du ein neues ein, ein leeres Feld behält das bisherige. Nimmst du den Haken weg, ist die Website wieder frei erreichbar, die Zugangsdaten bleiben gespeichert. Entwurf und Vorschau behalten ihre [eigenen Zugangsdaten](freigabe.md).

!!! warning "Kein Schutz vor Rateversuchen"
    StaticHub sperrt nach falschen Eingaben niemanden. Für vertrauliche Inhalte wähle ein langes Passwort. Browser merken sich die Zugangsdaten bis zum Schließen.

Meldet das Portal, dass Caddy die Einstellungen nicht übernommen hat, ist ein neuer Schutz **noch nicht aktiv**. Siehe [Betrieb](betrieb.md). [Auslieferungsknoten](knoten.md#passwortschutz) übernehmen den Schutz beim nächsten Abgleich.

## Sicherheit

- Strikte Content-Security-Policy auf allen Portal-Seiten, ohne Inline-Skripte. HTMX wird als feste Version (2.0.11) mit dem Projekt ausgeliefert, nicht von einem CDN geladen.
- CSRF-Schutz auch für HTMX-Anfragen über den Header `X-CSRFToken`.
- Fragmente und Vollseiten werden über `Vary: HX-Request` getrennt, damit Caches sie nicht verwechseln.
- Statische Dateien (`/static/`) müssen in Produktion von Caddy ausgeliefert werden (siehe Betriebsanleitung, folgt in Etappe 5).
