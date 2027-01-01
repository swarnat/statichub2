# KI-Website-Editor für StaticHub

Dieses Konzept beschreibt das Zielbild. Den Umsetzungsstand führt [TODO.md](../TODO.md).
Die erste Ausbaustufe bearbeitet direkt auslieferbares HTML, CSS und JavaScript.
Der Editor unterstützt außerdem ein festes Hugo-Extended-Profil und ein pro Quellrepository editierbares Memory. Die optionale Analyse startet mit den verfügbaren `AGENTS.md` und `README.md` des Projektverzeichnisses. Die KI wählt weitere Pfade über die Lesewerkzeuge `list_files` und `read_file` am festgehaltenen Commit aus. Die technischen Berechtigungen und die Zuordnung von Hugo-URLs zu Inhaltsdateien bestimmt der Worker unabhängig vom Modell. Details stehen in der [Betriebsanleitung](../pages/editor.md).

## Arbeitsablauf im Portal

Für eine konfigurierte Domain öffnet ein Mitglied den Bereich **KI-Editor**.
Das HTML-Inventar stammt aus dem festgehaltenen Commit des Zielbranches.

| Auswahl | Eingabe und Schreibbereich |
|---|---|
| Bestehende Unterseite | URL mit Autovervollständigung, optional eine Stelle in Freitext. Nur die zugehörige Datei ändern. |
| Keine Einschränkung | Den Website-Ordner bearbeiten, etwa für einen Footer auf allen Seiten. |
| Neue Unterseite | Pfad, Titel und Inhalt angeben. Bestehende Seiten als Gestaltungsvorlage lesen. Keine vorhandene Datei überschreiben. |

Zu jeder Auswahl gehören ein Änderungswunsch, optionale Uploads und ein Schalter
für Bildgenerierung mit verbleibendem Kontingent. Neue Medien sind in jedem
Bereich zulässig. Die Navigation auf weiteren Seiten oder gemeinsames CSS erfordern
bei eingeschränkten Aufträgen eine ausdrückliche Erweiterung des Schreibbereichs.

Der Python-Harness klärt fehlende Angaben im deutschen Dialog. Antworten, weitere
Uploads und Folgeaufträge bleiben gespeichert. HTMX aktualisiert den Fortschritt
mit Live-Region, Links und Formulare funktionieren auch ohne JavaScript.

Nach der Bearbeitung zeigt das Portal eine Zusammenfassung, Dateiliste,
Medienvorschau, Text-, Link- und Formularänderungen, Bildschirmfotos und
optional den Quellcode-Diff. Zur Auswahl stehen **Weiter bearbeiten**,
**Verwerfen** und **Ins Repository übernehmen**. Jede Änderung einschließlich
Medien erzeugt einen neuen prüfbaren Stand und entwertet alte Bestätigungen.

## Rechte, Git und Freigabe

Der Editor ist anfangs deaktiviert. Plattform-Admins konfigurieren pro Domain
GitHub oder GitLab (auch selbst gehostet), Server, Projekt, Zielbranch,
Website-Verzeichnis, Token und Inferenzprofile. Ein Verbindungstest prüft Zugriff,
Verzeichnis und ohne Nebenwirkung die Schreib- und PR-Rechte des Tokens. Repositorybeschränkte GitHub-Tokens bzw. GitLab-Projekttokens
werden getrennt von Deploy-Tokens verschlüsselt. Schlüssel kommen aus der
Laufzeitumgebung. GitHub.com und GitLab.com sind nur für den jeweils passenden Git-Anbieter
automatisch freigegeben. Für eigene Instanzen und KI-Dienste gelten die expliziten
Freigaben in `STATICHUB_EDITOR_ENDPOINTS`.

- `can_edit_source` erlaubt Bearbeitung und Uploads.
- `can_publish_source` erlaubt die Übernahme eines geprüften Vorschlags.
- `can_review` steuert weiterhin die Release-Freigabe.

Alle Aktionen prüfen das Domainobjekt, auch unmittelbar vor externen Schreibzugriffen.
Der Worker setzt den Ausgangscommit fest und stellt nur den Website-Ordner bereit.
Eine Freigabe bindet Ausgangscommit, Diff, Medien und Prüfergebnis. Bei fremden
Änderungen neu prüfen, Konflikte anzeigen, niemals den Zielbranch erzwingen.

Der Worker erstellt einen gemeinsamen Commit auf `statichub/edit-<uuid>` und
einen PR bzw. MR und führt ihn selbst zusammen, sobald Branchschutz und Prüfungen es
erlauben. Benutzer brauchen keinen Git-Zugang. Die Prüfung im Portal steht als
Nachweis im PR bzw. MR und im Merge-Commit. Danach liest der Worker den Stand neu ein. Bei unklarem Ausgang
erst den Git-Zustand abgleichen. Die bestehende CI liefert das Artefakt aus.
Der Commit verknüpft Auftrag und Deployment. Git-Übernahme, Draft und Live-Stand
sind getrennte Zustände. Vor der Übernahme im Direktmodus auf die mögliche
sofortige Veröffentlichung durch die CI hinweisen.

## Laufzeit und Isolation

Django speichert Aufträge in PostgreSQL. Ein vertrauenswürdiger Editor-Worker
vermittelt Git, Inferenz, Medien und Prüfungen außerhalb der HTTP-Anfragen.
Der Compose-Dienst `editor-runner` verarbeitet pro Auftrag einen eigenen
kurzlebigen Prozess ohne Netzwerk und mit schreibgeschütztem Grundsystem.
Nur die geprüften Textquellen dieser Domain gelangen über den Unix-Socket
in den Arbeitsspeicher. Das einzige Volume enthält den Socket. Der Worker
prüft die zurückgegebenen Dateien erneut und vermittelt API-Anfragen.
Keine fremden Quellen, Releases, Git-Metadaten, Tokens, Datenbankzugänge,
Docker-Sockets oder allgemeiner Netzwerkzugriff im Harness. Keine freie Shell,
Paketinstallation oder Ausführung von Repo-Skripten. Pfade, Links, Dateitypen,
Größen und tatsächlichen Diff unabhängig vom Modell prüfen. CPU, RAM, Prozesse
und Laufzeit begrenzen. Zunächst einen Editor-Auftrag gleichzeitig ausführen.

## Werkzeuge und Prompts

| Werkzeug | Vertrag |
|---|---|
| `list_files`, `read_file`, `search_text` | Paginierte Pfade, Fundstellen und begrenzte Ausschnitte. Hash nach vollständiger Lektüre. |
| `replace_text` | Genau einen eindeutigen Treffer ersetzen. |
| `replace_file` | Zuvor gelesene Datei nur bei passendem SHA-256 vollständig ersetzen. |
| `create_file` | Neue zulässige Datei kollisionsfrei anlegen. |
| `list_media`, `generate_image` | Medienpfade bereitstellen und Bilder innerhalb des Kontingents erzeugen. |
| `ask_user` | Dialog pausieren, bis eine Antwort vorliegt. Nur bei fehlenden Angaben oder nötigen Theme-Änderungen. |
| `request_validation`, `finish` | Prüfung anfordern und Vorschlag abschließen. Keine Selbstfreigabe. |

Der Textadapter nutzt OpenAI-kompatible Chat Completions mit strukturierten
Werkzeugaufrufen. Pro Antwort sind bis zu acht Lesezugriffe oder ein gemeinsamer
Schreibvorgang für bis zu acht verschiedene Dateien erlaubt. Die Ausführung erfolgt
in Reihenfolge mit eigener Antwort pro Aufruf-ID. Bei einem Schreibfehler wird
die gesamte Gruppe zurückgenommen. Bildgenerierung, Dialog und Abschluss
verlangen einzelne Aufrufe. Profile enthalten API-Adresse, Modell, verschlüsselten Schlüssel,
Timeout, Kontext-, Ausgabe- und Aufruflimits. Nur relevante Inhalte übermitteln.
Kein automatischer Anbieterwechsel. System-, Werkzeug- und Bildprompts sind
englisch. Benutzereingaben bleiben unverändert, der Dialog deutsch und Website-Texte
in der Ausgangssprache, sofern keine Übersetzung gewünscht ist.

Die KI darf alle Projektquellen ändern, die gewählte Seite ist nur der Ausgangspunkt.
Themes, versteckte Dateien, CI-Dateien sowie `security`, `module` und Verzeichnisse der
Hugo-Konfiguration bleiben gesperrt, weil vor dem Merge kein Entwickler mehr prüft.

Der Hub protokolliert je Bearbeitung die Modellversuche mit Kontextbedarf,
Werkzeugaufrufen in Worten und gekürzten Antworten. Optional sehen Plattform-Admins verschlüsselt gespeicherte
Anfragen und Antworten. Der Worker fasst ältere Werkzeuggruppen lokal zusammen
und bewahrt Arbeitskopie, Dialog und Projekt-Memory.

Am Durchgangs- oder Sitzungslimit sichert der Hub nach der letzten Werkzeuggruppe
einen verschlüsselten Zwischenstand. Die ausdrückliche Fortsetzung lädt ihn nach
erneuter Rechte- und Git-Prüfung in eine neue Arbeitskopie. Der Benutzer kann
stattdessen die bisherigen Änderungen ohne weitere Inferenz prüfen lassen.

Django-Admins pflegen globale oder domainspezifische englische Vorlagen für
`system`, `analyze_request`, `clarification`, `edit_page`, `create_page`,
`global_edit`, `image_generation`, `validate_changes` und `summarize_changes`.
Versionen je Auftrag festhalten und ältere Fassungen erneut aktivierbar machen.
Prompts können keine technischen Rechte verändern.

## Uploads und Bildgenerierung

JPEG, PNG, WebP, GIF und PDF akzeptieren. Dateityp und Inhalt prüfen, SVG, HTML,
Archive und Programme ablehnen. Standardlimits sind 20 MB je Datei, 100 MB und
20 Uploads je Auftrag. Auch Bildabmessungen und dekodierte Pixel begrenzen.
Dateinamen normalisieren, um einen Hash ergänzen und Kollisionen prüfen.
Für den Webroot `public/` liegt ein Bild etwa in `public/media/team-a83f21.jpg`.
Der Harness erhält `/media/team-a83f21.jpg`, Originalname, Typ, Herkunft,
optionale Beschreibung und Bildmaße. Für Website-Medien keine Binärdaten an das Textmodell senden.

Bei Vision-fähigem Textprofil bis zu vier private Referenzbilder gesondert
am Entwurf verwalten. Der Gateway ergänzt geprüfte JPEG-Daten ohne Metadaten
erst beim Aufruf des Textmodells. Keine Übergabe an Runner oder Git.
Vorlagen bei Übernahme oder Verwerfen des Entwurfs löschen.

Eine separat konfigurierbare Bild-API nutzt zunächst `/v1/images/generations`.
Englischen Bildprompt, Zweck, Formatwunsch und Namen entgegennehmen. Der Worker
prüft die Base64-Antwort, speichert WebP, PNG oder JPEG und liefert URL, Maße,
Typ und Restkontingent zurück. Qualität, Größen, Modell, Schlüssel, Zeitlimit
und Monatskontingent sind getrennt konfigurierbar. Standardmäßig bis zu drei
Generierungen pro Auftrag ohne Einzelbestätigung. Kontingent atomar reservieren,
bei unklarem Ausgang keine blinde Wiederholung. Nutzung je Domain, Auftrag und
Benutzer erfassen. Ein Ausfall soll unabhängige Textarbeit nicht blockieren.

Medien bleiben bis zur Freigabe privat. Unbenutzte neue Dateien kennzeichnen
und standardmäßig aus dem Commit ausschließen. Temporäre Arbeitskopien und
verworfene Medien nach der Aufbewahrungsfrist entfernen. Release-Historie erhalten.

## Prüfung und Abnahme

Den bestehenden isolierten Playwright-Dienst über Unix-Socket erweitern.
Editor-Vergleiche erhalten über begrenzte IPC nur Ausgangsstand und Vorschlag
des jeweiligen Auftrags. Kein gemeinsamer Editor-Mount. Ein Browser pro Job,
frischer Kontext je Aufnahme, gemeinsame Warteschlange mit Vorrang für Releases.
Alle HTML-Seiten auf Desktop und Mobilgeräten vergleichen. Pixel, Struktur,
Links, Formulare, fehlende lokale Ressourcen einschließlich PDFs, JavaScript-Fehler
und Änderungen außerhalb des Ziels anzeigen. Maximal zwei Korrekturrunden.
Unvollständige Prüfungen sperren die Übernahme. Unerwartete Auswirkungen separat
bestätigen. Der Vergleich verändert weder Draft noch Live-Zeiger.

Aufträge, Nachrichten, unveränderliche Vorschläge, Medien, Prüfungen,
Veröffentlichungen und Verbrauch persistent speichern. Sichere Schritte nach
Neustart fortsetzen. Mit PostgreSQL, lokalen API-Attrappen und Browser-Tests
Domaintrennung, veraltete Hashes, Upload-Grenzen, Kontingente bei Parallelität,
wiederholte Freigaben und Git-Konflikte prüfen. Praktisch eine einzelne Seite,
globalen Footer und neue Seite mit Foto, PDF und generiertem Bild durchspielen.
Verwerfen und Übernehmen bis zum CI-Deployment getrennt abnehmen.
