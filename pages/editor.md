# KI-Editor konfigurieren

Der Editor benötigt die Standardvariante mit dem [Profil](setup.md#dienste-auswahlen) `editor`. Der isolierte Browser startet auch ohne visuellen Release-Review.

Plattform-Admins können das Seitenverzeichnis aus Git einlesen. Mitglieder
mit Bearbeitungsrecht können einen privaten Auftragsentwurf speichern und
verwerfen. Bei freigeschaltetem Bildprofil können sie Bilder anfordern. Der Python-Harness erstellt nach dem Start einen Vorschlag. Für die Übernahme des eigenen Vorschlags sind beide Editorrechte erforderlich.

## Rechte pro Domain

Öffne im Portal die Domain und wähle **Mitglieder**. Beide Rechte sind
anfangs ausgeschaltet. Ein Übernahmerecht allein öffnet keine privaten Entwürfe.

- **Website-Quellen bearbeiten** ist für Personen vorgesehen, die Vorschläge erstellen.
- **Ins Quellrepository übernehmen** ist für Personen vorgesehen, die eine Änderung freigeben.

Die bestehende Release-Freigabe bleibt davon unabhängig.

## Englische Anweisungen pflegen

Öffne als Plattform-Admin unter `/admin/` den Bereich **KI-Editor → Promptversionen**.
Für jeden der neun Einsatzzwecke gibt es eine englische Grundvorlage.

1. Öffne eine Vorlage und passe den englischen Text an. Trage keine Zugangsdaten ein.
2. Lass die Domain für eine globale Vorgabe leer oder wähle die gewünschte Domain aus.
3. Speichere die Vorlage. Die Liste zeigt eine neue Versionsnummer und den Autor.

Die höchste Versionsnummer für Domain und Einsatz hat Vorrang. Fehlt eine solche
Vorlage, gilt die neueste globale Version für diesen Einsatz. Änderungen an globalen
Vorlagen ersetzen keine eigenen Domainvorlagen. Um eine alte Fassung wieder zu
verwenden, öffne sie und speichere sie erneut mit demselben Einsatz und derselben Domain.

## Grenzen für Quelländerungen

Bei statischen Websites akzeptieren die Dateiwerkzeuge HTML, CSS und JavaScript sowie bei Template-Projekten die beiden unten genannten JSON-Dateien. Pro Datei gelten höchstens 5 MiB. Versteckte Dateien und der Ordner `media/` sind für diese Werkzeuge
gesperrt. Die Seitenauswahl begrenzt, welche Dateien geändert werden dürfen.
Ein Text wird nur bei genau einem Treffer ersetzt. Vor einem vollständigen
Ersatz muss die KI die aktuelle Fassung gelesen haben. Ein anderer Inhalt
oder eine inzwischen bearbeitete Datei erfordert erneutes Lesen.

## Verbindungen vorbereiten

Für Quellrepositorys auf **GitHub.com** und **GitLab.com** genügt die Anbieterauswahl.
Die öffentlichen Git-APIs sind fest hinterlegt. Wenn du sie bisher in
`STATICHUB_EDITOR_ENDPOINTS` eingetragen hast, kannst du diese beiden Einträge
entfernen. Text- und Bilddienste sowie eigene Git-Server benötigen weiterhin
die genaue HTTPS-Basisadresse in der [Serverkonfiguration](setup.md#ki-editor).
Nutze für die Einrichtung zunächst Testwerte. Der Admin speichert die Einstellungen
ohne Verbindungstest. Ein aktivierter Eintrag allein startet keinen Auftrag.

1. Lege unter **KI-Editor → Textprofile** ein Modell mit vollständiger API-Basisadresse
   und den gewünschten Grenzen für Anfragen und Token an.
2. Lege bei Bedarf unter **Bildprofile** einen separaten Anbieter, die Bildgröße,
   das Format und die Qualität fest.
3. Wähle unter **Quellrepositorys** die Domain. Unter **Git-Zugang** wählst du den Anbieter und trägst den Projektpfad wie `verein/website` sowie das Zugriffstoken ein.
4. Nur für eine eigene Instanz öffnest du **Eigener Git-Server (optional)** und trägst die freigegebene API-Adresse ein. Bei bestehenden eigenen Instanzen ist der Abschnitt aufgeklappt. Leere das Feld für den Wechsel zurück zum öffentlichen Dienst und ersetze das Token.
5. Lege unter **Website-Quellen** den Zielbranch und das Projektverzeichnis wie `public` fest. Für das Stammverzeichnis bleibt das Feld leer.
6. Ordne die Profile zu. Ohne Bildprofil oder mit Monatslimit null ist die
   Bildgenerierung gesperrt. Der Standard pro Auftrag sind drei Bilder.

Ein Zugriffstoken ist zur Aktivierung des Repository-Eintrags erforderlich.
API-Schlüssel und Git-Tokens werden mit `STATICHUB_SECRETS_KEY` verschlüsselt.
Ein leeres Passwortfeld behält den bisherigen Wert. Verwende **Zugriffstoken entfernen** im Repository oder **Schlüssel entfernen** im KI-Profil,
um ihn zu löschen. Beim Wechsel von Zieladresse, Anbieter, Projekt oder Domain
musst du den Schlüssel neu eingeben oder entfernen.

## Projekttyp und Projektwissen

Wähle unter **Website-Quellen** den Projekttyp und das Verzeichnis, in dem das Projekt beginnt. Für ein ganzes Repository lasse das Verzeichnis leer. Liegt etwa die Hugo-Konfiguration unter `site/hugo.toml`, trage `site` ein.

- **Automatisch erkennen** prüft die StaticHub-Manifeste (`.statichub/hugo.json` ergibt Hugo), danach eine Hugo-Konfiguration zusammen mit einem Ordner `content/`. Sonst sucht der Worker HTML-Seiten und zuletzt analysierbare individuelle Quellen.
- **Statisches HTML** erwartet direkt auslieferbare Dateien. **StaticHub Templates** erfordert das [Manifest](templates.md).
- **Hugo** baut den festgehaltenen Git-Stand bereits bei der Leseprüfung. Das erzeugte Verzeichnis `public/` gehört nicht ins Feld Projektverzeichnis.
- **Individuell** erlaubt auch Markdown, YAML, JSON, TOML, CSV, Sass und TypeScript in typischen Quellordnern wie `src/`, `pages/`, `templates/` oder `data/`. Ohne direkt auslieferbare HTML-Seiten kannst du eine Analyse speichern. Die Bearbeitung bleibt dann gesperrt. Es gibt keinen frei konfigurierbaren Build-Befehl. Wähle dieses Profil nur für eine direkt auslieferbare Website, wenn du Vorschläge übernehmen möchtest.

Markiere nach dem Speichern das Quellrepository in der Liste und starte **Projekt analysieren und Memory ersetzen**. Beim ersten Modellaufruf sendet der Worker aus dem Projekt nur die vorhandenen Dateien `AGENTS.md` und `README.md` mit jeweils bis zu 3.000 Zeichen. Maßgeblich ist das **Projektverzeichnis**. Steht dort `site`, sucht der Worker nach `site/AGENTS.md` und `site/README.md`. Für Dokumente an der Wurzel des Repositorys lasse das Feld leer. Fehlen beide Dokumente, startet die KI ohne Dateiinhalte.

Das Modell kann selbst Ordner mit `list_files` durchsuchen und über `read_file` weitere UTF-8-Quellen anfordern. Pro Abruf sieht es bis zu 60 Einträge oder 3.000 Zeichen und kann weiterblättern. Es darf dabei auch Buildskripte und Vorlagen wie `build.py` oder `views/room.j2` lesen. Es kann in der Analyse keine Dateien bearbeiten, Befehle ausführen oder Bilder bestellen. Bilder und andere Dateien ohne lesbaren Text erscheinen in der Auflistung nur als Anzahl je Dateityp. Dadurch erkennt das Modell auch reine Bildordner und kann fehlende Ordner sicher feststellen. Typische Schlüsselnamen erscheinen nur als Anzahl gesperrter Einträge, versteckte Dateien gar nicht. Bei Hugo liest das Modell auch die Dateien eines Themes aus einem [Git-Submodul](#theme-als-git-submodul), zum Beispiel dessen Shortcodes. Halte alle zugelassenen Projektdateien frei von Zugangsdaten und vertraulichen Informationen.

Eine Analyse kann mehrere kostenpflichtige Modellaufrufe auslösen. Sie endet nach höchstens zehn Aufrufen oder früher am Limit des Textprofils. Mit nur einem Aufruf kann die KI ausschließlich die Einstiegsdokumente auswerten. Bei knappem Kontext oder beim letzten Aufruf erhält das Modell einen gesonderten Zusammenfassungsauftrag ohne Werkzeuge. Bei Bedarf kürzt der Worker ältere Ergebnisse. Bleibt die Zusammenfassung leer, wird sie abgeschnitten, enthält sie einen Werkzeugaufruf als Text oder überschreitet sie 6.000 Zeichen, versucht der Worker den Abschluss mit vorhandenen Informationen höchstens einmal erneut. Das Profilbudget gilt auch dafür.

**„Memory unverändert“** neben Seitenzahl und Commit bedeutet, dass die Git-Leseprüfung erfolgreich war und die KI-Analyse fehlgeschlagen ist. Die geprüften Seiten sind im Portal verfügbar. Kontrolliere das bisherige Memory, bevor du es für einen neuen Auftrag verwendest. Bei einer abgeschnittenen Antwort prüfe das Ausgabelimit des Textprofils. Bei einer ungültigen Werkzeuganfrage prüfe die Werkzeugunterstützung des Modells. Starte anschließend **Projekt analysieren und Memory ersetzen** erneut. Ohne prüfbare Seiten bleibt der Editor gesperrt.

Öffne nach Abschluss den Eintrag. Unter **Projektwissen** findest du den analysierten Commit, den englischen Analyse-Prompt und das editierbare **Projekt-Memory**. Der Harness erhält das Memory bei jeder Bearbeitung als Kontext. Es kann weder Rechte erweitern noch einen Build-Befehl bestimmen. Halte dauerhafte Vorgaben unter **Projektspezifische Anweisungen** auf Englisch fest. Eine neue Analyse ersetzt das Memory und behält diese Vorgaben. Bei Wechsel von Domain, Git-Ziel, Branch, Projekttyp oder Verzeichnis wird das Memory gelöscht.

Mit **KI-Analyse bei Strukturänderungen** prüft der Worker bei jeder Git-Leseprüfung die Liste der lesbaren Projektquellen, beide Einstiegsdokumente, zentrale Layouts, Konfigurationen, den Commit eines Theme-Submoduls und den Analyse-Prompt auf Änderungen. Ein geänderter Absatz allein löst keine neue Analyse aus. Die Option ist anfangs ausgeschaltet. Für eine erzwungene Aktualisierung nutze erneut die Analyse-Aktion. Prüfe nach dem Speichern im Admin den Git-Stand erneut.

### Skills hinterlegen

Ein Skill ist eine Anleitung im Format `SKILL.md`, zum Beispiel für die Shortcodes deines Themes. Du hinterlegst ihn einmal per Adresse und wählst ihn bei jedem Quellrepository aus, das ihn braucht.

1. Öffne im Django-Admin **KI-Editor → Skills** und füge die Adresse hinzu, etwa `https://github.com/swarnat/statichub-hugotheme/blob/main/skills/hugo-theme-statichub/SKILL.md`. Links zur Dateiansicht auf GitHub oder GitLab wandelt StaticHub in die direkte Adresse um.
2. Lade die Liste nach einigen Sekunden neu. Der Status **Geladen** zeigt, dass der Worker Name, Beschreibung und Inhalt übernommen hat.
3. Öffne das Quellrepository und verschiebe den Skill unter **Projektwissen** in die rechte Liste. Über das Pluszeichen kannst du dort auch direkt einen neuen Skill anlegen.
4. Speichere und starte den [Git-Lesezugriff](#git-lesezugriff-prufen) erneut.

Die KI sieht zuerst nur Name und Beschreibung. Passt ein Skill zum Auftrag, liest sie die ganze Datei. Das kostet zusätzliche Token. Das Portal nennt die Skills eines Dialogs über dem Verlauf.

- StaticHub speichert den geladenen Stand. Änderungen an der Quelle gelten erst nach der Aktion **Skills neu laden** oder erneutem Speichern. Prüfe den Inhalt danach im Eintrag.
- Ändert sich ein Skill oder die Auswahl, enden laufende Dialoge mit einer Meldung. Starte sie neu.
- Scheitert das Laden, bleibt der bisherige Stand aktiv. Den Grund zeigen der Status und das Docker-Log.
- Die Adresse muss ohne Anmeldung über HTTPS erreichbar sein. Weiterleitungen, interne Adressen und private Repositorys funktionieren nicht. Der Worker braucht ausgehendes HTTPS zu diesem Server.
- Die Datei braucht am Anfang `name` und `description`, höchstens 64 KiB sind möglich. StaticHub lädt nur diese eine Datei. Weitere Webseiten, auf die sie verweist, kann die KI nicht öffnen. Dateien im [Theme](#theme-als-git-submodul) kann sie nachschlagen.
- Ein Skill erweitert weder Rechte noch Werkzeuge. Hinterlege trotzdem nur Quellen, denen du vertraust, denn die KI richtet sich nach dem Text.

### Hugo-Projekte

Der Dienst `editor-hugo` nutzt Hugo Extended 0.152.2 ohne Netzwerk. Er braucht ein eigenständig baubares Projekt mit lokalen Layouts und optional einem Theme. Das Theme kann eingecheckt oder als [Git-Submodul](#theme-als-git-submodul) unter `themes/` eingebunden sein. Hugo-Module und npm-Builds werden nicht nachgeladen. Je Stand sind höchstens 90 MiB und 20.000 Dateien vorgesehen. Sowohl die Seitenliste als auch der Build haben jeweils 120 Sekunden Zeit. Viele Bildgrößen verlängern den Build.

Scheitert ein Build, nennt die Leseprüfung die Ursache:

| Meldung | Vorgehen |
|---|---|
| Nach 120 Sekunden abgebrochen | Bei `editor-hugo` in der Compose-Datei `cpus` auf `2.0` erhöhen, sofern der Server genug Kerne hat, oder weniger Bilder verarbeiten lassen |
| Abgelehnt | Hugo-Ausgabe mit `docker compose logs --tail 100 editor-hugo` ansehen |
| Vom System beendet | `mem_limit` von `editor-hugo` erhöhen |
| Überschreitet das Limit | Ausgabe auf höchstens 90 MiB und 20.000 Dateien verkleinern |
| Dienst nicht erreichbar | `docker compose ps editor-hugo` prüfen, alle Editor-Dienste auf dieselbe Image-Version bringen |

Die Seitenauswahl entsteht aus dem Abgleich von `hugo list all` mit der HTML-Ausgabe. Wähle eine veröffentlichte Inhaltsseite mit Quelldatei in `content/`. Auch eine im Frontmatter festgelegte URL wird berücksichtigt. Automatisch erzeugte Übersichtsseiten ohne eigene Inhaltsdatei werden im Browservergleich berücksichtigt. Für gemeinsame Vorlagen eignet sich **Keine Einschränkung**. Neben Inhalten sind passende Quellen in `layouts/`, `assets/`, `static/`, `data/` und `i18n/` sowie die Hugo-Konfiguration [mit Ausnahmen](#was-die-ki-bearbeiten-darf) bearbeitbar.

Für eine neue Seite wie `/team/` ist `content/team/index.md` vorgesehen. Medien landen ohne eigene [Uploadordner](#uploadordner-festlegen) im Git-Projekt unter `static/media/` und sind als `/media/…` verfügbar. Der Editor baut den Ausgangsstand und den Vorschlag getrennt und prüft beide im vorhandenen Browser. Bei einem fehlerhaften Vorschlag oder fehlenden erwarteten URLs gibt es maximal einen automatischen Korrekturversuch im Aufruflimit. Ein fehlerhafter Vergleich blockiert die Übernahme. Das gilt auch, wenn eine bisher erzeugte HTML-Seite wie eine Schlagwortübersicht verschwinden würde.

Die auszuliefernde Website baut nach dem Merge die Website-CI oder [StaticHub selbst](hugo.md), nicht dieser Dienst. Baut die CI, gleiche Hugo-Version, Einstellungen und Ausgabe mit der Vorschau ab.

#### Theme als Git-Submodul

Der Worker lädt Submodule unter `themes/` automatisch, sobald er ein Hugo-Projekt baut. Maßgeblich ist der im Website-Repository festgehaltene Commit des Themes. Die Adresse liest er aus `.gitmodules` im Stammverzeichnis des Repositorys, auch wenn ein Projektverzeichnis eingestellt ist. Eine Einstellung im Admin ist nicht nötig. Das Theme bleibt schreibgeschützt. Bei der Projektanalyse kann die KI seine Textdateien lesen, um Shortcodes und Parameter im Memory festzuhalten. Auszüge gehen dabei an den Textdienst. Auch bei der Bearbeitung kann sie Layouts, Shortcodes und Dokumentation des Themes lesen und durchsuchen. Ändern kann sie diese Dateien nie. Um eine Theme-Vorlage anzupassen, legt sie im Website-Repository denselben Pfad an, etwa `layouts/shortcodes/card.html`. Der Worker ruft das Theme dafür bei jedem Durchgang ab.

| Ort des Themes | Zugriff |
|---|---|
| Derselbe Git-Server wie die Website | Mit dem hinterlegten Zugriffstoken. Private Themes brauchen damit Leserecht im Theme-Projekt. |
| GitHub.com oder GitLab.com, Website liegt woanders | Ohne Zugangsdaten. Nur öffentliche Themes sind möglich. |
| Anderer Server | Gesperrt |

- HTTPS-, SSH- und relative Adressen wie `../mein-theme.git` funktionieren. Der Worker liest immer über die HTTPS-API und benötigt keinen SSH-Schlüssel.
- Ein GitLab-Projekttoken gilt nur für ein Projekt. Verwende für ein privates Theme ein Gruppentoken mit Zugriff auf beide Projekte. Beschränke das Token auf die benötigten Projekte, denn Schreibberechtigte im Website-Repository bestimmen die Submodul-Adresse.
- Der Worker braucht ausgehendes HTTPS zu `api.github.com` und `codeload.github.com` beziehungsweise zu `gitlab.com`, wenn Themes dort liegen. GitHub begrenzt anonyme Abfragen je IP-Adresse. Bei HTTP 403 oder 429 später erneut prüfen.
- Die Ordner `exampleSite/` und `images/` des Themes sowie versteckte Dateien werden ausgelassen. Verknüpfungen und weitere Submodule in den Hugo-Ordnern eines Themes sind gesperrt.
- Submodule für nicht gebaute Ordner wie `public/` werden ignoriert. In `content/`, `layouts/`, `assets/`, `static/`, `data/` und `i18n/` sind sie gesperrt.
- Das Theme zählt zu den Größen- und Zeitlimits des Projekts und muss zur Hugo-Version des Dienstes passen.

Beginnt ein Prüffehler mit **Theme-Submodul**, nennt er den betroffenen Pfad. Bei HTTP 301 wurde das Theme-Projekt umbenannt: Trage die neue Adresse in `.gitmodules` ein. Bei HTTP 404 fehlt das Projekt, der Commit oder das Leserecht. Die Website-CI muss Submodule ebenfalls laden, etwa mit `submodules: recursive` bei `actions/checkout` oder `GIT_SUBMODULE_STRATEGY: recursive` in GitLab CI.

## Git-Lesezugriff prüfen

Starte den optionalen [Editor-Worker](setup.md#ki-editor).

| Anbieter | API-Basisadresse | Nötige Rechte des Tokens |
|---|---|---|
| GitHub.com | automatisch `https://api.github.com` | Auf das Zielrepository begrenztes Token mit **Contents: Read and write** und **Pull requests: Read and write** |
| GitLab.com | automatisch `https://gitlab.com/api/v4` | Projekttoken mit Scope `api` und Rolle Developer. Dürfen im geschützten Zielbranch nur Maintainer mergen, Rolle Maintainer |
| Eigene Instanz | z. B. `https://git.example.org/api/v4` oder `https://github.example.org/api/v3` | Wie beim jeweiligen Anbieter |

1. Speichere das Quellrepository mit Token. Die Prüfung startet nach jedem Speichern von selbst, auch vor Aktivierung des Editors.
2. Lade die Liste unter **KI-Editor → Quellrepositorys** neu. Nach Abschluss siehst du die Zahl der Seiten und die Commit-ID oder einen Fehler. Öffne den Eintrag für die vollständige Seitenliste.
3. Kontrolliere die Spalte **Token-Rechte**. Fehlende Rechte stehen dort einzeln, zum Beispiel „Dem Token fehlt: Pull requests: Read and write“. Ergänze sie beim Git-Anbieter.
4. Aktiviere **Editor aktivieren** und speichere.

Nach einer Änderung beim Git-Anbieter startest du die Prüfung von Hand: Eintrag markieren, Aktion **Git-Zugriff, Token-Rechte und Seiten prüfen** wählen und auf **Ausführen** klicken. Mache das auch einmal nach dem Update auf diese Version. Vorher steht bei bestehenden Repositorys **Ungeprüft**.

Die Prüfung liest den Branch, die Dateiliste und bei Template-Projekten das Manifest. Die spätere CI prüft sie nicht.

Für die Token-Rechte ändert der Hub nichts im Repository. GitHub nennt die Rechte eines Tokens nicht. Der Hub sendet deshalb zwei absichtlich ungültige Anfragen, die GitHub nur mit passendem Recht als fehlerhaft statt als verboten ablehnt. Bei GitLab liest er Scope, Rolle und Branchschutz. Fehlt ein Recht, sperrt das Portal die Übernahme mit einem Hinweis. Lässt sich ein Recht nicht feststellen, bleibt die Übernahme möglich und die Ursache steht im Log. Eigene Regeln beim Anbieter, etwa Rulesets, zeigen sich erst bei der Übernahme.

Nach einer Übernahme aus dem Portal liest der Hub den neuen Stand selbst ein. Dasselbe passiert, sobald eine Bearbeitung einen fremden Commit bemerkt. Von Hand ist das nur nötig, wenn die Seitenauswahl nach einem eigenen Commit sofort aktuell sein soll. Ist **KI-Analyse bei Strukturänderungen** aktiv, kann jedes Einlesen eine kostenpflichtige Analyse auslösen.

Der Worker verwendet für die gesamte Prüfung denselben Commit. Der Website-Ordner
darf keine Symlinks enthalten. Submodule sind nur bei Hugo als [Theme](#theme-als-git-submodul) möglich. Versteckte Dateien, CI-Dateien
und Quellen im Medienordner stehen dem Editor nicht zur Bearbeitung zur Verfügung.
Für den Browser lädt der Worker auch schreibgeschützte Dateien wie CSV oder JSON
aus dem Website-Ordner. Versteckte Dateien bleiben ausgeschlossen. Bei statischen und individuellen Websites muss der gesamte Website-Ordner öffentlich auslieferbar sein. Bei Hugo- und Template-Projekten erhält der Browser nur die gerenderte Ausgabe. Die KI erhält Zugriff auf die bearbeitbaren Quellen, die ausgewählten [Skills](#skills-hinterlegen) und die Metadaten der Entwurfsmedien. Bei Hugo kommt das Theme zum Nachschlagen hinzu. Halte auch die Template-Daten frei von Zugangsdaten.
Die Leseprüfung ist auf 20.000 Einträge begrenzt. Gib bei größeren Repositories
das Unterverzeichnis der Website an. Eine gekürzte GitHub-Antwort gilt als Fehler.

Bei dauerhaftem Status **Eingereiht** prüfe den Worker mit
`docker compose logs --tail 50 editor-worker`. Bei HTTP 401 oder 403
prüfe das Zugriffstoken und seine Rechte. Bei HTTP 404 prüfe auch Projekt,
Zielbranch und Website-Verzeichnis. Der Worker folgt keinen Weiterleitungen.

## Private Referenzbilder

Aktiviere im **Textprofil** die Option **Unterstützt Bildeingaben (Vision)**, wenn Modell und Endpunkt bei Chat Completions Bilder als `image_url` mit eingebetteten JPEG-Daten und gleichzeitig Werkzeugaufrufe unterstützen. Standardmäßig ist die Option aus. Ein Bildgenerierungsprofil ist dafür nicht erforderlich.

Im Portal können Bearbeitende bis zu vier Standbilder (JPEG, PNG, WebP) pro Entwurf hochladen, auch bei Rückfragen und Korrekturen. Der Worker prüft die Bilder, korrigiert die Ausrichtung, begrenzt die lange Seite auf 1.536 Pixel und ersetzt das Original durch ein JPEG ohne Metadaten. Die Größenlimits für einzelne Dateien und den gesamten Entwurf gelten gemeinsam mit Website-Medien.

Der Upload startet direkt nach der Auswahl. Dabei geht noch keine Anfrage an die KI. Bei der Bearbeitung erhält der Textdienst mit **jedem Modellaufruf** die geprüften Vorlagen in Upload-Reihenfolge. Das kann Kosten verursachen. Der Hub veranschlagt je Bild 2.048 Kontexttoken. Der tatsächliche Verbrauch hängt vom Modell ab. Prüfe vorab, welche Daten der Anbieter verarbeiten und speichern darf.

Die Vorlagen bleiben außerhalb von Git, Website, Arbeitsverzeichnis des Runners und Bildgenerierungsdienst. Sie gehören zum privaten Entwurf in PostgreSQL und bleiben beim Zurücksetzen des Dialogs erhalten. Entferne sie einzeln oder verwirf den Entwurf. Nach erfolgreicher Übernahme über den Hub löscht er die Vorlagen automatisch. Bereits erstellte Backups bleiben davon unberührt.

## Medien in Auftragsentwürfen

Unter **Bilder und Dokumente** kannst du mehrere JPEG-, PNG-, GIF-, WebP- und
PDF-Dateien auswählen. Wähle vorher bei mehreren
[Uploadordnern](#uploadordner-festlegen) die passende Ablage. Der Upload startet direkt
nach der Auswahl und läuft im Hintergrund, während du weiterschreibst. Die Dateien landen im
privaten Auftragsentwurf, ein Speichern ist dafür nicht nötig. Nach der Inhaltsprüfung im
Editor-Worker erscheint automatisch eine Bildvorschau oder ein Link zum PDF. Ergänze bei
Bedarf eine Beschreibung. Beim Upload einer weiteren Datei kannst du die Beschreibung
bearbeiten; neue Eingaben bleiben bis zum Start oder Speichern im Formular. **Entfernen**
löscht eine Datei sofort. Das Verwerfen des Entwurfs löscht seine Medien.
Hast du den Entwurf in einem zweiten Fenster geändert, lade die Seite vor dem nächsten Upload neu.
Während einer laufenden Bildanfrage sind Uploads gesperrt.

Bei Rückfragen und Korrekturen im laufenden Dialog gehen neue Dateien zusammen mit deiner
Antwort an den Server. So bleibt ein bereits geprüfter Vorschlag unverändert, bis du
antwortest. Ohne JavaScript überträgt der Browser Dateien beim Speichern oder Starten.

Die angezeigte Ablage wie `/media/team-a38bf321fe7c2201.png` ist für die
spätere Einbindung vorgesehen. Die private Vorschau ist nur mit Anmeldung, für
die Person, die den Entwurf erstellt hat, und mit aktuellem Bearbeitungsrecht
verfügbar. Der Website-Pfad selbst ist erst nach einer Veröffentlichung erreichbar. Eine Ablage unter `assets/…` ist kein Website-Pfad, siehe [Uploadordner](#uploadordner-festlegen).

Die [Uploadgrenzen](setup.md#ki-editor) gelten für die Summe der vorhandenen
und neuen Dateien nach dem Entfernen. Vermeide identische Dateinamen mit
identischem Inhalt. Bei einem Fehler bleibt der bisherige Entwurf erhalten, und keine
Datei dieser Auswahl wird übernommen. Wähle die Dateien nach Korrektur erneut aus.

Der Worker prüft Bildformat und Dekodierung mit Pillow. Die Grenzen sind
16.384 Pixel je Kante, insgesamt 40 Millionen Pixel und 300 Einzelbilder.
Für PDF prüft pypdf die Dokumentstruktur. Erlaubt sind bis zu 2.000 Seiten.
Verschlüsselte Dokumente, Formulare, eingebettete Dateien und bestimmte aktive
Inhalte werden abgewiesen. Die Prüfung ersetzt keinen Virenscanner. Verwende
nur Dateien aus vertrauenswürdigen Quellen. Nach fehlgeschlagener Prüfung
entfernt der Worker den Dateiinhalt. Entferne den abgelehnten Eintrag aus
dem Entwurf, bevor du die Datei erneut hochlädst.

### Uploadordner festlegen

Ohne weitere Angaben landen Uploads unter `/media/`. Eigene Ordner legst du im
Quellrepository in der Datei `.statichub/uploads.yaml` fest. Bearbeitende wählen dann im
Portal einen dieser Ordner anhand seines Titels. Freie Pfade können sie nicht eingeben.

```yaml
folders:
  - title: Bilder für Inhaltsseiten
    path: assets/images
  - title: Dokumente
    path: static/downloads
```

- Die Datei liegt im eingestellten **Projektverzeichnis**, ohne diese Einstellung im
  Stammverzeichnis des Repositorys. Die Pfade gelten ab demselben Verzeichnis.
- Der erste Eintrag ist vorausgewählt. Ist die Datei vorhanden, stehen nur ihre Ordner zur
  Auswahl. Möchtest du `/media/` behalten, trage den Ordner ebenfalls ein, bei Hugo als
  `static/media`.
- Ein Ordner muss noch nicht existieren. Git legt ihn mit der ersten Datei an.
- Bis zu 50 Ordner sind möglich. Erlaubt sind Buchstaben ohne Umlaute, Ziffern, Punkt,
  Binde- und Unterstrich. Gesperrt sind versteckte Ordner, `api/`, `internal/` und Namen,
  die auf Zugangsdaten hindeuten.

| Projekttyp | Erlaubte Pfade |
| --- | --- |
| Statisches HTML, Individuell | Jeder Ordner im Projektverzeichnis |
| StaticHub Templates | Unterhalb von `public/` |
| Hugo | Unterhalb von `static/` oder `assets/`, ausgenommen `static/assets/` |

Dateien unter `static/` haben bei Hugo eine eigene URL: Aus `static/downloads/plan.pdf` wird
`/downloads/plan.pdf`. Dateien unter `assets/` verarbeitet Hugo selbst, etwa für verschiedene
Bildgrößen. Sie haben keine eigene URL. Die KI bindet sie über vorhandene Shortcodes oder
Vorlagen ein. Wähle `assets/…` deshalb nur, wenn dein Theme Bilder von dort lädt.

Wiederhole nach jeder Änderung der Datei den [Git-Lesezugriff](#git-lesezugriff-prufen).
Ist die Datei fehlerhaft, bricht die Prüfung ab und nennt `.statichub/uploads.yaml` mit dem
Grund. [Generierte Bilder](#bilder-generieren) landen weiterhin unter `/media/`.

## Bilder generieren

1. Gib die HTTPS-Basisadresse unter `STATICHUB_EDITOR_ENDPOINTS` frei, z. B. `https://api.openai.com/v1`. Das Bildprofil benötigt eine API mit `POST /images/generations` unterhalb dieser Basisadresse und genau einem Bild als `data[0].b64_json`. Der Worker lädt keine externen Bild-URLs nach.
2. Trage unter **Bildprofile** den Modellnamen und bei Bedarf den API-Schlüssel ein. Wähle eine vom Modell unterstützte Kombination aus Qualität, Größe und PNG, WebP oder JPEG.
3. Ordne im Quellrepository das Bildprofil zu und lege ein positives Monatslimit fest. Prüfe den Git-Zugang nach dem Speichern erneut.
4. Aktiviere im Portal die Bildgenerierung für den Entwurf. Öffne **Ein Bild für diesen Entwurf generieren**. Gib einen englischen Bildprompt ein und klicke auf **Bild jetzt anfordern**. Der Bilddienst erhält den Bildprompt und die Modellparameter. Die übrigen Entwurfsdaten und Uploads bleiben im Hub.
5. Lade nach Abschluss die Seite neu. Das geprüfte Ergebnis erscheint als **KI-generiert** in der Medienliste. Den Bildprompt entfernt der Worker nach Abschluss aus der Warteschlange.

**Für später speichern** allein löst keine Anfrage aus. Eine Bildanfrage kann Kosten
verursachen. Prüfe vorab den Preis beim Anbieter. Während der Bearbeitung
solltest du den Entwurf nicht ändern. Andernfalls kann das Bild nicht mehr
zugeordnet werden, auch wenn bereits Kosten entstanden sind.

Unter **KI-Editor → Bildgenerierungen** siehst du die reservierten Versuche mit
Domain, Benutzer, Modell, Zeitpunkt, Status und Aufruf-ID. Es gelten sowohl
das Limit pro Entwurf als auch das Monatslimit pro Domain (Kalendermonat UTC).
Jeder reservierte Versuch zählt, auch bei Fehler oder verworfenem Entwurf.
Bei **Ausgang unklar** prüfe die Abrechnung des Anbieters, bevor du ein weiteres
Bild anforderst. Der Worker wiederholt einen reservierten Aufruf nicht automatisch.

## Bearbeitung und Prüfung

1. Richte eine HTTPS-Basisadresse für den Textdienst ein. Der Worker verwendet `POST /chat/completions` mit `max_tokens`, `tool_choice=required` und `parallel_tool_calls=true`. Der Endpunkt muss strukturierte Werkzeugaufrufe unterstützen. Ein einzelner Aufruf je Antwort genügt. Wähle das Kontextlimit passend zum Modell. Der Hub [schätzt die Eingabe](#kontextverwaltung) und reserviert das Ausgabelimit.
2. Wähle im [Portal](portal.md#ki-editor) eine Seite aus und starte **Änderung mit KI vorbereiten**. Der Textdienst erhält die englischen Vorlagen, den Auftrag, die Dialoghistorie, Medienangaben und angeforderte Quelltexte. Stelle sicher, dass der Betreiber des Dienstes diese Daten verarbeiten darf. Halte vertrauliche Inhalte aus dem Website-Verzeichnis heraus.
3. Beantworte Rückfragen. Die KI darf [alle Projektdateien](#was-die-ki-bearbeiten-darf) ändern und fragt dafür nicht um Erlaubnis. Die Promptversionen bleiben für diesen Auftrag fest. Im Portal siehst du die [Aufruflimits für Durchgang und Sitzung](#pausieren-und-fortsetzen). Wenn du die Bildgenerierung aktivierst, kann die KI sie im Rahmen der Kontingente eigenständig nutzen.
4. Kontrolliere die Quelländerungen und den Playwright-Vergleich. Klappe dazu eine Seite pro Gerät auf. **Slider** legt beide Stände übereinander, die Trennlinie verschiebst du mit der Maus, dem Finger oder dem Regler. **Nebeneinander** zeigt beide Aufnahmen, **Unterschiede** markiert geänderte Stellen rot. **Geänderte Stelle** zeigt nur den Ausschnitt mit den Änderungen. Die Links **Vorher**, **Nachher** und **Unterschiede** öffnen die Aufnahme in voller Größe. Bei neuen Seiten gibt es nur **Nachher**. Bleibt ein Bild der Website innerhalb des [Zeitlimits](review.md) ungeladen, meldet die Prüfung einen Fehler statt einer unvollständigen Aufnahme. Bei relativen Links berücksichtigt die Prüfung das erste `<base href>` der jeweiligen Seite. Neue Fehler wie fehlende lokale Links und JavaScript-Ausnahmen sperren die Übernahme. Fordere im Dialog eine Korrektur an. Du kannst weitere Bilder und PDF-Dateien mitsenden. Der Textdienst erhält bei der nächsten Antwort bis zu 20 Befunde zu neuen Fehlern und unerwarteten Änderungen. Scheitert der Browserdienst, kannst du die Prüfung nach der Fehlerbehebung erneut starten.
5. Die Git-Arbeitskopie ist auf 100 MiB begrenzt. Für den Vergleich gelten die Seiten- und Pixelgrenzen des [visuellen Reviews](review.md). Pro Vorschlag werden höchstens 100 MiB Aufnahmen gespeichert. PostgreSQL enthält auch private Entwürfe, Medien, Dialoge und Diffs. Berücksichtige das bei Speicherplanung und Sicherungen.

### Was die KI bearbeiten darf

Die ausgewählte Seite sagt der KI, wo du die Änderung erwartest. Bearbeiten darf sie alle Quellen im Projektverzeichnis, auch gemeinsame Vorlagen, Styles, Daten und die Hugo-Konfiguration. Ändert sich dadurch eine andere Seite, markiert die Browserprüfung sie mit **Außerhalb der Zielseite** und verlangt vor der Übernahme eine Bestätigung.

Rückfragen stellt sie, wenn eine nötige Angabe fehlt oder nur eine Änderung am Theme hilft. Gesperrt bleiben:

- Themes unter `themes/` und Submodule. Einzelne Theme-Dateien überschreibt die KI im Projekt, zum Beispiel in `layouts/`.
- Versteckte Dateien und Ordner, darunter `.github/`, sowie Dateien mit Namen wie `secrets` oder `token`.
- In der Hugo-Konfiguration `security`, `module` und alle Verzeichnisangaben wie `publishDir`. Damit ließen sich in der CI Programme oder fremde Dateien einbinden.

## Kontextverwaltung

Bei der Bearbeitung zerlegt ein lokaler Tokenizer den Text in kurze Wortteile, Zahlen und Satzzeichen. Die Schätzung umfasst auch Werkzeuge, System-Prompt, Dialog, Projekt-Memory und Referenzbilder. Ein Puffer von 15 % auf den Text und die vom Dienst gemeldeten Eingabetoken helfen, Unterschätzungen während einer Runde zu korrigieren. Je nach Modell und Chatformat kann der tatsächliche Bedarf abweichen.

Im **Textprofil** sind folgende Werte voreingestellt.

| Einstellung | Standard | Wirkung |
|---|---|---|
| Kontext automatisch komprimieren | Aktiv | Entfernt überholte Leseergebnisse und fasst ältere Werkzeugaufrufe lokal zusammen. |
| Komprimierung ab | 75 % | Der Hub versucht, die jüngste Werkzeuggruppe vollständig zu behalten. Die reservierte Ausgabe kann die Verdichtung früher auslösen. |
| Geschätzte Token je Werkzeugergebnis | 4.000 | Begrenzt Leseergebnisse. Parallele Abrufe teilen sich den verfügbaren Platz. |
| Zeilen je Lesevorgang | 200 | Längere Dateien und sehr lange Einzelzeilen kann das Modell abschnittsweise lesen. |

Die Zusammenfassung kostet keinen Modellaufruf. Sie enthält eine begrenzte Liste von Arbeitsschritten mit Pfaden und Status. Auftrag, Dialog, Projekt-Memory, Referenzbilder und die Arbeitskopie bleiben erhalten. Bei der Suche erhält das Modell Treffer mit Zeilennummern und Ausschnitten. Die vollständige Ersetzung einer Datei setzt voraus, dass das Modell sie zuvor vollständig und zusammenhängend gelesen hat.

Prüfe bei einer Fehlermeldung im **KI-Protokoll** zuerst den Grundbedarf. Belegen bereits Auftrag, Anweisungen, Dialog, Werkzeugdefinitionen und Bilder den verfügbaren Kontext, hilft die Zusammenfassung der Werkzeugaufrufe nicht weiter. Dann kleinere Aufträge, weniger Referenzbilder oder ein Modell mit größerem Kontext wählen. Die Einstellungen gelten für die Bearbeitung, die Projektanalyse hat eigene Grenzen.

## KI-Protokoll

Im Textprofil speichert **KI-Protokoll** standardmäßig Metadaten. Im Editor sieht der Autor für jeden abgeschlossenen Modellversuch Zeitpunkt, Modell, Laufzeit, Kontextbedarf, Größe der letzten Werkzeugergebnisse und Fehler. Jeder Schritt steht in Worten da, etwa „Liest content/kontakt.md, Zeilen 1 bis 50“, darunter die gekürzte Antwort (höchstens 400 Zeichen). Das Protokoll ist zugeklappt und bleibt nach dem Öffnen auch beim Aktualisieren offen. Die angezeigte Schätzung gilt jeweils für eine Anfrage. Die gemeldeten Token oben im Dialog summieren mehrere Aufrufe. Ein Dienst kann die Nutzungsdaten weglassen. Vom Hub wegen des Kontextlimits abgewiesene Anfragen erscheinen im Protokoll und verbrauchen keinen Modellaufruf. Die gekürzten Angaben enthalten Auszüge aus Quelldateien und liegen unverschlüsselt in PostgreSQL. Bekannte Schlüsselmuster werden gefiltert. Über **Aus** deaktivierst du neue Einträge.

**Debug-Protokoll für Plattform-Admins** ergänzt für künftige Aufrufe Anfrage, Systemanweisungen, Werkzeugdefinitionen, Nachrichten einschließlich Werkzeugergebnissen und die Modellantwort mit Werkzeugargumenten. Nur Superuser erhalten diese Details über die Einzelansicht oder beim JSON-Export. Unter **KI-Editor → KI-Bearbeitungen** können sie auch Protokolle anderer Autoren exportieren. Der Export enthält alle noch vorhandenen Versuche des Dialogs einschließlich Wiederholungen.

Der Worker verschlüsselt Debug-Daten mit dem vorhandenen Secret-Schlüssel. HTTP-Header und angehängte Bilddaten fehlen im Protokoll. Bekannte Schlüsselmuster werden gefiltert. Freitext und Quellcode können weiterhin vertrauliche Daten enthalten. Halte Projekte frei von Zugangsdaten, aktiviere Debug nur kurz und behandle heruntergeladene Dateien vertraulich. Bei fehlender Verschlüsselung oder über 512 KiB Detaildaten bleibt nur der Metadatensatz.

Die Aufbewahrung pro neuem Eintrag beträgt standardmäßig sieben Tage (einstellbar von 1 bis 90). Abgelaufene Einträge sind sofort unsichtbar und werden vom laufenden Editor-Worker entfernt. Das Verwerfen des Dialogs löscht auch sein Protokoll. Die Frist gilt unabhängig von Sicherungen und heruntergeladenen Kopien.

## Pausieren und fortsetzen

Im **Textprofil** begrenzt **Aufrufe je Durchgang** die selbstständige Bearbeitung nach einer Eingabe (1 bis 1.000, bei neuen Profilen 100). Bestehende Profile behalten beim Update ihre Einstellung, häufig 20. Prüfe sie nach dem Update. **Aufrufe je Sitzung** gilt vom Start bis zum Verwerfen des Dialogs (Standard 500). Der Wert 0 hebt nur das Sitzungslimit auf. Jeder weitere Durchgang erfordert eine Aktion im Portal.

Bei 80 % warnt das Portal während der Bearbeitung. Nach dem letzten erlaubten Aufruf führt der Runner die zugehörige Werkzeuggruppe noch aus. Fordert das Modell eine Rückfrage oder den Abschluss an, zeigt der Editor dieses Ergebnis wie gewohnt. Andernfalls pausiert er. **Fortsetzen** gibt höchstens einen weiteren Durchgang bis zum Sitzungslimit frei. Am Sitzungslimit kann ein Admin den Wert im bestehenden Textprofil erhöhen. Antworten, weitere Änderungen und Wiederholungen starten einen neuen Durchgang. Die Gesamtzahl der Aufrufe, der Tokenverbrauch und Bildkontingente bleiben erhalten. Automatische Build-Korrekturen nutzen das Restbudget des Durchgangs.

Der Hub speichert den letzten Pausenstand verschlüsselt in PostgreSQL mit dem vorhandenen Secret-Schlüssel. Dazu gehören die geänderten Dateien, der Werkzeugverlauf und die Lesepositionen. Dieser Stand gehört zum privaten Dialog und ist unabhängig von der Aufbewahrungsfrist des KI-Protokolls. Beim Fortsetzen prüft der Worker Rechte, Konfiguration und Git-Commit erneut. Bereits ausgeführte Werkzeuge werden beim Laden nicht erneut aufgerufen. Die nächste Pause ersetzt den Stand. Ein reguläres Ergebnis oder das Verwerfen des Dialogs löscht ihn.

**Bearbeitung beenden und Zwischenstand prüfen** startet für vorhandene Änderungen den normalen Quellvergleich und die Browserprüfung ohne weiteren Modellaufruf. Der Zwischenstand kann unvollständig sein. Prüfe ihn vor einer separaten Freigabe sorgfältig.

## Bearbeitung wiederholen

Bei einem Kontextfehler prüfe im zugeordneten Textprofil, ob Modell, Kontextlimit und Ausgabelimit zusammenpassen. Passe die Werte bei Bedarf an und klicke im Portal auf **Erneut versuchen**. Ohne Anpassung kann derselbe Fehler erneut auftreten. Das bestehende Textprofil und der API-Endpunkt müssen gleich bleiben. Der Hub prüft auch den Git-Stand und die übrige Projektkonfiguration erneut.

Bei einem Fehler bleibt der letzte Pausenstand erhalten. Fehlt er, nutzt der Worker den letzten gespeicherten Vorschlag und die letzte Eingabe. Schritte seit dem letzten gespeicherten Stand können erneut nötig sein. Bereits vor dem Update fehlgeschlagene Aufträge besitzen keinen Pausenstand.

## Mehrere Werkzeugaufrufe

Eine Modellantwort kann bis zu acht Aufrufe enthalten. Der Worker zählt sie als eine Modellanfrage. Das spart bei mehreren Seiten zusätzliche Anfragen. Der Harness verarbeitet die Aufrufe innerhalb eines Auftrags der Reihe nach.

- Lesen, Auflisten und Suchen lassen sich kombinieren.
- Schreibvorgänge für unterschiedliche Dateien können zusammen erfolgen. Bestehende Dateien müssen vorher gelesen worden sein. Scheitert ein Vorgang, nimmt der Harness alle Änderungen dieser Antwort zurück.
- Rückfragen, Bildgenerierung und Abschluss müssen jeweils einzeln erfolgen. Der Harness lehnt gemischte Gruppen und mehrere Schreibvorgänge für dieselbe Datei ab. Das Modell kann sie innerhalb des Aufruflimits einzeln wiederholen.

Aktualisiere `editor-worker`, `editor-hugo` und `editor-runner` gemeinsam. Die Standardvorlage für Zusammenfassungen bittet um höchstens 35 Wörter. Eigene Vorlagen und bereits gestartete Aufträge behalten ihre bisherige Fassung. Zum Ausprobieren mit einem eigenen Modell gibt es einen [optionalen Test mit einer fiktiven Website](qualitaet.md#ki-editor-mit-echtem-textmodell).

## Template-Projekte

Bei [Manifest v2](datenquellen.md) liest der Editor die Beispieldaten aus `.statichub/preview/` für beide Renderläufe. Er fragt keine API ab. Die Quell- und Beispieldateien bearbeitest du direkt in Git.

Wähle als Git-Verzeichnis den Projektstamm, in dem der Ordner `.statichub/` liegt. Die [bisherigen Manifestnamen](deployment.md#projektdateien-in-statichub) werden ebenfalls erkannt. Die Leseprüfung ordnet die URLs aus dem Manifest ihren Dateien in `_pages/` zu. Nur aufgeführte Seiten erscheinen zur Auswahl. Für eine gemeinsame Kopfzeile unter `_includes/` wähle am besten den globalen Auftrag. Prüfe anschließend die Auswirkungen auf alle verweisenden Seiten.

Als JSON-Quellen sind ausschließlich `.statichub/templates.json` und `_data/site.json` zugelassen. Styles und Skripte liegen unter `public/`. Geprüfte Medien mit der URL `/media/…` landen in Git unter `public/media/…`. Dieser Ordner bleibt für Quelländerungen gesperrt. Lege neue Template-Seiten in Git mit Manifest-Eintrag und passender Datei unter `_pages/` an und wiederhole die Leseprüfung. Der Auftrag **Neue Unterseite** endet bei Template-Projekten mit einem Hinweis. Das Entfernen bestehender Seiten blockiert die Browserprüfung.

Der Editor-Worker erzeugt aus Git-Stand und Vorschlag getrennte temporäre Webroots mit dem [Deployment-Renderer](templates.md). Nur die öffentlichen Ergebnisse gelangen zum Browser. Bei fehlendem Renderer oder fehlerhaftem Rendering bleibt die Freigabe gesperrt. Der Quellvergleich, die Prüfsumme und der PR oder MR beziehen sich weiterhin auf Quelländerungen und geprüfte Medien. Prüfe nach dem CI-Upload zusätzlich das tatsächliche Release.

## Git-Übernahme

Personen mit dem Recht zur Übernahme brauchen keinen Zugang zum Git-Anbieter. Sie prüfen den Vorschlag im Portal und klicken auf **Änderungen übernehmen**. Den Rest erledigt der Hub.

Verwende ein eigenes Testprojekt für die erste Abnahme. Die nötigen Rechte des Tokens stehen unter [Git-Lesezugriff prüfen](#git-lesezugriff-prufen). Verwende keine Identität, die Schutzregeln umgehen darf. Erzwinge beim Anbieter die gewünschten Prüfungen und beschränke das Deployment auf den Zielbranch.

1. **Einreichen.** Der Worker schreibt alle Änderungen und Medien als einen Commit auf `statichub/edit-<uuid>` und öffnet einen PR oder MR. Schon das kann CI-Jobs starten. Der Dialog ist danach für Änderungen gesperrt.
2. **Warten.** Meldet der Anbieter den PR oder MR als bereit, übernimmt der Worker ihn. Sonst versucht er es alle 20 Sekunden erneut, nach 15 Minuten alle 5 Minuten, insgesamt 24 Stunden. Rote oder fehlende Pflichtprüfungen umgeht der Hub nie. Bei GitHub müssen alle Prüfungen am PR grün sein, auch freiwillige.
3. **Übernehmen.** Vor dem Merge vergleicht der Hub Quellcommit und Zielbranch. Die Beschreibung des PR oder MR und der Merge-Commit halten fest, dass der Vorschlag im Portal geprüft und freigegeben wurde, mit Zusammenfassung und Zahl der geprüften Seiten. Namen stehen nicht darin. Verbietet GitHub Merge-Commits, nutzt der Hub Squash oder Rebase.
4. **Aktualisieren.** Der Hub liest den neuen Stand ein. Die [CI](ci.md) muss die vollständige Commit-ID nach dem Merge mitliefern, dann zeigt das Portal, ob die Änderung live ist. Im Freigabemodus ist weiterhin eine separate Release-Freigabe erforderlich.

!!! warning "Pflichtfreigaben beim Git-Anbieter"
    Verlangt der Zielbranch die Freigabe durch eine weitere Person, wartet die Übernahme auf sie. Soll die Prüfung im Portal genügen, schalte diese Pflicht für den Zielbranch ab und behalte die automatischen Prüfungen.

| Meldung | Bedeutung |
|---|---|
| Wartet auf automatische Prüfungen | Läuft von allein weiter. **Übernahme abbrechen und verwerfen** beendet das Warten. |
| Nach 24 Stunden noch blockiert | Prüfe den PR oder MR beim Anbieter. Behebe die Ursache und klicke auf **Erneut versuchen**. |
| An anderer Stelle geändert | Jemand hat seit Beginn der Bearbeitung einen Commit auf den Zielbranch geschrieben. Dialog verwerfen und neu starten, der Auftragstext bleibt erhalten. |
| Beim Git-Anbieter geschlossen | Jemand hat den PR oder MR ohne Merge geschlossen. |
| Darf hier noch keine Änderungen übernehmen | Dem Token fehlen Rechte. Sie stehen im Django-Admin unter **Token-Rechte**. |

Branch, PR-Nummer und Commit stehen im Portal unter **Technische Details**. Nach einem Abbruch oder Fehler bleiben Branch und PR oder MR beim Anbieter bestehen. Schließe sie dort bei Bedarf. Ein erneuter Versuch nach einem Fehler beim Einreichen nutzt einen neuen Branch mit angehängter Nummer.
