# Self-hosted Deployment-Server für statische Websites

Diese Datei ist zugleich Konzept und Arbeitsauftrag für den AI Harness. Sie kann vollständig ins Repository oder in den Harness übernommen werden.

## Ziel

Betreibe mehrere statische Websites auf einem gemeinsamen Server. Jedes Projekt veröffentlicht unabhängig aus seiner CI. Der Server übernimmt das fertige statische Artefakt unabhängig von Generator, Frontend-Framework und Build-Verzeichnis. Pro Domain können Administratoren Deploy-Tokens, Freigabemodus, dynamische Endpunkte, Secrets und LogLynx-Statistiken konfigurieren.

Der wichtigste Anwendungsfall ist die **Erkennung unbeabsichtigter Änderungen durch KI**. Wenn nur die Kontaktseite geändert werden sollte, müssen Änderungen an Navigation, Startseite, Links oder Layout anderer Seiten im Review sichtbar werden. Jede veröffentlichte und jede verworfene Revision bleibt dauerhaft verfügbar.

## Architektur und Betriebsrahmen

| Bestandteil | Verantwortung |
|---|---|
| Caddy | Öffentliches HTTPS, statische Auslieferung nach registriertem Hostnamen, Reverse Proxy für dynamische Endpunkte, JSON-Access-Logs |
| Django | Admin, Benutzerportal, Domainrechte, Deploy-API, Revisionen, Freigabe, Secret-Verwaltung, Funktionsausführung und Statistikansicht |
| PostgreSQL | Anwendungsdatenbank für Domains, Berechtigungen, Revisionen, verschlüsselte Secrets, Jobzustände und Audit |
| Playwright-Worker | Dauerhaft eingeplante Review-Jobs abarbeiten und Desktop- sowie Mobil-Screenshots erzeugen. Auf der Ziel-VM zunächst einen Browser-Job gleichzeitig ausführen. |
| LogLynx | Zentraler Einlesedienst für Caddy-Access-Logs und interne Statistik-API |
| CI, zum Beispiel GitLab CI | Den projektspezifischen Build ausführen, die fertigen statischen Dateien paketieren und mit dem Domain-Token über HTTPS hochladen |

Zielumgebung ist eine eigene VM mit **2 vCPU und 8 GB RAM**. Nutze Caddy und Django als gemeinsame Dienste, zum Beispiel über systemd. Der Worker und LogLynx sind ebenfalls gemeinsame Dienste. Der Betrieb ist ohne Coolify und ohne Website-Container vorgesehen. Django und LogLynx erhalten interne Listener. Caddy sieht die statischen Release-Dateien lesend. Django verwaltet Schreibzugriffe auf den Release-Speicher. Setze PostgreSQL von Beginn an ein, auch für lokale Entwicklung und Integrationstests. Auf der Ziel-VM kann PostgreSQL als lokaler Dienst mit eigenem Datenverzeichnis laufen. Konfiguriere für Django eine eigene Datenbankrolle und beziehe die Zugangsdaten aus der Laufzeitumgebung.

## Domains, Zugänge und Rollen

- Eine Domain hat einen eindeutigen normalisierten Hostnamen, eine Einstellung für Direkt- oder Freigabemodus, einen Live-Stand, genau eine feste Draft-Domain, höchstens einen aktiven Draft und einen LogLynx-Schalter. Ein Deployment-Ziel entspricht hier einer konfigurierten Produktionsdomain. Reserviere die eigenen Admin-, API- und Preview-Hosts.
- Plattform-Admins verwalten Domains, Mitglieder, Deploy-Tokens und Secrets. Sie können eine Live-Domain mit einem selbst gewählten Zugangspaar schützen, das Caddy auf Master und Knoten prüft. Gespeichert wird nur ein bcrypt-Hash. Pro Domain werden Rechte für Release-Prüfung und Freigabe, Statistik und gegebenenfalls Funktionskonfiguration vergeben. Prüfe jede dieser Berechtigungen serverseitig am konkreten Objekt. Das Portal soll auch für Benutzer ohne Django-Admin-Zugang funktionieren.
- Ein CI-Token gilt für genau eine Domain und nur für den Deployment-Upload. Zeige zufällig erzeugte Token-Werte einmalig an, speichere sie gehasht und unterstütze Widerruf sowie Rotation. Der CI-Token hat keine Freigabe-, Secret- oder Statistikrechte.
- Speichere Secret-Werte pro Domain und Umgebung verschlüsselt. Der Anwendungsschlüssel liegt geschützt auf dem Host und separat von Datenbank und Repo. YAML, Revisionen und Logs enthalten nur Referenzen beziehungsweise technische Metadaten. Dokumentiere Backup und Wiederherstellung von PostgreSQL, Release-Dateien und Anwendungsschlüssel. Prüfe den Restore zusammenhängend, damit Release-Zeiger auf vorhandene Artefakte zeigen und Secret-Werte wieder entschlüsselt werden können.

## Deployment, Revisionen und Rollback

1. Die CI lädt ein Archiv mit den fertigen statischen Dateien hoch. Ohne Manifest entspricht dessen Wurzel dem späteren Webroot. Mit `.statichub/templates.json` v1 erzeugt der Deployment-Worker einmalig im privaten Staging einen separaten Webroot aus Seiten und öffentlichen Assets. Der eingeschränkte Go-Renderer läuft ohne Plattform-Secrets und mit gesperrtem Netzwerk. Nur der fertige Webroot dient als Artefakt für Analyse, Preview, Review, Freigabe und Rollback. Das private Originalarchiv bleibt je Domain erhalten. Die Revision bindet Archiv-, Eingabe- und Ausgabehash sowie die Rendererversion. Siehe [Template-Vertrag](pages/templates.md). Die Quellstruktur und der Name des Ausgabeordners sind projektspezifisch. Verarbeite nur vollständige Uploads. Prüfe Archivtyp, Datei- und Größengrenzen. Akzeptiere nur reguläre Dateien und Verzeichnisse innerhalb des Zielverzeichnisses. Entpacke in einen privaten Staging-Bereich und überführe den Stand erst nach erfolgreicher Validierung in den Release-Speicher.
2. Speichere jede angenommene Revision unveränderlich mit Domain, Artefakt-Hash, Git-Commit, optionaler Pipeline-Referenz, Zeit und dem zugehörigen Stand der Funktionskonfiguration. Ein wiederholter Upload mit derselben Idempotenzkennung und denselben Daten liefert dieselbe Revision zurück. Eine Wiederverwendung der Kennung mit anderen Daten ist ein Konflikt.
3. Im **Direktmodus** wird der validierte Stand nach technischen Deployment-Prüfungen live. Im **Freigabemodus** wird er zum aktiven Draft. Ein neuer Draft ersetzt den bisherigen nur als aktiven Zeiger. Die feste Draft-Domain liefert ab dann den neuen Stand aus. Ein fehlgeschlagener Upload verändert weder Draft noch Live-Stand.
4. Eine Freigabe benennt explizit den geprüften Draft und dessen Vergleichsbasis. Serialisiere Freigaben, Upload-Veröffentlichungen und Rollbacks pro Domain. Hat sich Draft, Live-Stand oder geprüfte Konfiguration inzwischen geändert, fordere einen neuen Review. Ein abgeschlossener Job für einen überholten Draft bleibt sichtbar, kann aber keine neuere Revision freigeben.
5. Die Live-Aktivierung schaltet einen Release-Zeiger atomar um. Caddy und Django leiten statische Dateien und dynamische Konfiguration aus derselben aktiven Release-ID ab. Ein PostgreSQL-Commit und der Dateisystemwechsel lassen sich unabhängig voneinander abschließen. Definiere daher den Release-Zeiger als maßgeblichen Live-Stand und plane eine idempotente Wiederherstellung der Metadaten nach einem Abbruch zwischen Dateisystemwechsel und Datenbank-Update ein. Ein Rollback aktiviert eine vorhandene Revision ohne Neubau und wird im Audit protokolliert.
6. **Keine automatische Löschung von Revisionen.** Auch ersetzte und verworfene Drafts bleiben erhalten. Identische Daten dürfen intern dedupliziert werden, solange jede Referenz wiederherstellbar bleibt. Überwache den freien Speicher und lehne bei Platzmangel neue Deployments mit einer verständlichen Fehlermeldung ab.

## Preview und visueller Review

- Jedes Deployment-Ziel erhält beim Anlegen genau eine zufällig benannte, feste Draft-Subdomain, etwa `d-k7m4qx.preview.example.net`. Sie zeigt immer auf den aktiven Draft. Sobald ein neuer Draft bereitsteht, ist er unter derselben Adresse erreichbar. Nach Veröffentlichung oder Verwerfen des aktuellen Drafts zeigt die Adresse einen Hinweis, solange kein neuer Draft vorliegt. Ältere Revisionen bleiben im Verlauf und sind dort mit ihren Prüfergebnissen auffindbar.
- Die Draft-Vorschau erfordert HTTP Basic Auth mit festen Zugangsdaten je Domain. Berechtigte sehen sie im Management und können das Passwort dort erneuern. Zusätzlich können sie befristete oder unbefristete, einzeln widerrufbare Gastzugänge für dieselbe Adresse erstellen. Alle Zugänge gelten auch für jeden folgenden Draft der Domain. Eine zweite feste Adresse (`l-` statt `d-`) zeigt mit denselben Zugängen den Live-Stand, auch wenn die Produktionsdomain noch auf einen anderen Server zeigt. Funktionen laufen dort ebenfalls nur in der Vorschau-Umgebung. Admin-Sitzungen und produktive Secrets gehören nicht in die Preview.
- Richte Preview-DNS und HTTPS über einen Wildcard-Eintrag und ein passendes Zertifikat ein. Neue Produktionsdomains müssen vor der Auslieferung registriert sein. Wenn Caddy On-Demand TLS verwendet, entscheidet ein interner Freigabe-Endpunkt anhand der registrierten Domains über Zertifikatsanfragen. Für Produktionsdomains, die noch auf einen anderen Server zeigen, lässt sich die Zertifikatsanfrage je Domain ausschalten.
- Verwende **genau das hochgeladene Artefakt** für Preview und Produktion. Interne Links und Asset-URLs müssen dabei innerhalb der richtigen Revision bleiben. Bevorzuge hostunabhängige interne Links und Assets. Prüfe die Handhabung von Canonical-URLs, absoluten Produktionslinks und externen Abhängigkeiten anhand des Beispielprojekts. Ein unbeabsichtigter Wechsel auf die Live-Site soll im Review sichtbar werden.
- Erstelle das URL-Inventar aus **allen generierten HTML-Dateien beider Revisionen**. Beispiel: `index.html` wird zu `/`, `kontakt/index.html` zu `/kontakt/`, `impressum.html` zu `/impressum.html`. Behandle Redirects und Kollisionen explizit. Neue und entfernte URLs müssen erscheinen, auch wenn sie in keiner Navigation verlinkt sind.
- Rendere Baseline und Draft in derselben festgelegten Playwright-Umgebung. Der Worker bindet beide Revisionen per ID an den internen Review-Zugriff, damit ein Wechsel des aktiven Drafts während eines Jobs den Vergleich nicht verfälscht. Erzeuge für jede vorhandene HTML-Seite Desktop- und Mobil-Screenshots in voller Seitenhöhe. Setze Browser-Version, Viewport, Fonts, Locale und Zeitzone reproduzierbar. Stabilisiere Animationen und Ladeverhalten. Halte den Browser getrennt von Admin, Produktions-Secrets und internen Diensten. Definiere explizit, welche externen Ressourcen geladen werden dürfen.
- Vergleiche Pixel und strukturelle Merkmale wie Seitentitel, sichtbaren Text, Links und Formularziele. Eine Änderung an gemeinsamem CSS muss auch dann auffallen, wenn die HTML-Dateien unverändert sind. Stelle `Live | Draft | Differenz` dar, ergänzt um die konkreten Text- und Linkänderungen. Ein Screenshot deckt den erfassten Seitenzustand ab. Lege für wichtige interaktive Zustände bei Bedarf gezielte Browser-Szenarien an.
- Zeige zuerst geänderte, hinzugekommene, entfernte und fehlgeschlagene Seiten. Biete Filter nach Änderungsart und Gerät an. Leere, unvollständige oder fehlgeschlagene Prüfungen gelten als Fehler und sperren im Freigabemodus die Veröffentlichung. Beim ersten Release ohne Live-Stand werden alle Seiten als neu gezeigt.
- Ein berechtigter Mensch hinterlegt erwartete URL-Pfade für den Review, unabhängig vom CI-Upload. Änderungen außerhalb dieser Liste werden als **unerwartet** hervorgehoben und müssen explizit bestätigt werden. Die Bestätigung gilt nur für den zugehörigen Vergleich von genau zwei Revisionen.
- Führe Browser-Jobs außerhalb des HTTP-Requests aus. Speichere Jobstatus und Fortschritt, erlaube einen erneuten Prüflauf und lasse Wiederholungen idempotent arbeiten. Playwright-Aufrufe zur Live-Vergleichsrevision laufen über einen internen Review-Host, damit sie keine Besucherstatistik erzeugen.

## Versionierter Rahmen für dynamische Funktionen

Jede Funktion ist ein vertrauenswürdiges Python-Modul in Django und wird explizit unter einem stabilen Namen registriert. Neue Konfigurationen verweisen auf eine implementierte Version. Inkompatible Änderungen bekommen eine neue Version. Alte Revisionen behalten ihren Konfigurationsstand. Behalte benötigte Funktionsversionen verfügbar oder melde beim Rollback klar, welche Laufzeitvoraussetzung fehlt.

| Schnittstelle | Verbindliches Verhalten |
|---|---|
| Funktionstyp | Kennung inkl. Version, Konfigurationsschema, Eingabeschema, Ausgabeformat, erlaubte Ausführungsmodi und Preview-Verhalten |
| Endpunkt | Domain, HTTP-Methode, exakter Pfad unter `/api/`, registrierter Funktionstyp, Zielkonfiguration und Zugriffsregel |
| Ausführungskontext | Domain, Release-ID, Umgebung, Ausführungs-ID, geprüfte Identität soweit vorhanden und Zugriff auf die für die Funktion erlaubten Secret-Referenzen |
| Gemeinsame Prüfung | Schema-Validierung, Zugriffskontrolle, Request-Größe, Rate-Limits, Timeout, definierte HTTP-Fehler, Audit und technische Logs mit Ausführungs-ID |
| Hintergrundjob | Persistenter Zustand, klarer Auftrag, Idempotenz und Wiederholungsregeln pro Aktion. Halte Datenbanktransaktionen kurz. Eindeutige technische Fehler und unklarer Ausgang einer externen Aktion erhalten unterschiedliche Zustände. |
| Preview | Expliziter Modus pro Funktion, etwa feste Testantwort, Simulation oder freigegebener Testdienst. Schreibende Produktionsaktionen sind in der Vorschau gesperrt. |

Konfiguration aus dem Admin ist maßgeblich. Eine optionale `routes.yaml` kann Einstellungen deklarativ abbilden. Ein YAML-Import wird validiert und autorisiert. Eine CI-Identität für statische Deployments darf weder Endpunkte noch Ziele oder Secret-Zuordnungen selbst ändern. Neue Python-Funktionen werden regulär mit dem Django-Dienst ausgeliefert. Eine isolierte Laufzeit für hochgeladenen Code ist ein späteres, separates Vorhaben.

Beispiel für einen Endpunkt, dessen SMTP-Ziel im Admin einer Domain zugeordnet ist:

```yaml
method: POST
path: /api/contact
function: send_mail.v1
access: public
execution: queued
preview:
  mode: simulate
config:
  delivery_profile: contact_inbox
  template: contact_message
```

- **`send_mail.v1`** validiert Formularfelder und unterstützt klassische HTML-Formulare oder JSON. Absender und Empfänger stammen aus dem freigegebenen Zustellprofil. Die Besucheradresse kann als validiertes Reply-To gesetzt werden. Ein erfolgreich eingereihter Job bedeutet, dass die Anfrage angenommen wurde. Ein unklarer SMTP-Ausgang löst keine blinde Wiederholung aus.
- **`http_read.v1`** ruft ein vorher freigegebenes Ziel mit festgelegten HTTP-Parametern und einem optionalen Token aus dem Secret-Speicher auf. Request-Daten dürfen keine Ziel-URLs oder Authentifizierungsdaten wählen. Begrenze Zielnetz, Redirects, Timeout und Antwortgröße. Gib ausschließlich die vereinbarten Ergebnisfelder zurück.
- **Statistikadapter** nutzt dieselben Domainrechte und den internen HTTP-Client für LogLynx. Die allgemeine Website-Funktionskonfiguration erhält darüber keinen Zugang zur LogLynx-API.

## LogLynx und Statistik pro Domain

- Im Admin wird **pro Domain** entschieden, ob Caddy ihre Requests in das gemeinsame JSON-Access-Log für LogLynx schreibt. Neue Domains starten mit deaktivierter Erfassung. Preview-, Review- und Admin-Hosts bleiben draußen. Änderungen an der Liste werden als validierte Caddy-Konfiguration übernommen. Ein normales Website-Deployment benötigt dafür keinen Reload.
- Eine LogLynx-Instanz liest das Access-Log. Beim Abschalten endet die Erfassung neuer Einträge für die Domain. Bereits importierte Statistiken folgen der konfigurierten Aufbewahrung der Analytics-Daten. Diese ist unabhängig von der dauerhaften Aufbewahrung der Revisionen.
- Django bietet die Ansicht **Statistik** pro Domain. Die API von LogLynx bleibt intern. Django prüft die Domainberechtigung vor jeder Abfrage und bezieht den Hostnamen aus dem geprüften Domain-Objekt. Browser-Eingaben können den Zeitraum wählen, auch zwei freie Tage innerhalb der Aufbewahrung, aber keine freien LogLynx-Zielhosts, API-Pfade oder Hostfilter vorgeben. Ein etwaiger Cache muss Domain und Zeitraum berücksichtigen und darf die Rechteprüfung nicht umgehen.
- Nutze für den ersten Ausbau `GET /api/v1/stats/summary`, `GET /api/v1/stats/timeline` und `GET /api/v1/stats/top/paths`. Setze serverseitig beispielsweise `service=verein.example.de&service_type=host`. Zeige Requests, Traffic-Verlauf, häufige Pfade und die Verteilung nach Ländern. Werkzeuge aus der CI und Browser, die sich über ein Cookie abmelden, schreibt Caddy nicht ins Log. Sind Statistikdaten vorübergehend nicht verfügbar, bleibt das Portal nutzbar und zeigt den Zustand an.

## Arbeitsauftrag für den AI Harness

Setze das Konzept im bereitgestellten Repository um. Prüfe zuerst Repository, vorhandene Konventionen und Anweisungen. Starte bei einem leeren Repo mit einem nachvollziehbaren Django-Projekt. Sämtliche Zugangsdaten und Beispiel-Domains im Repository sind Platzhalter. Nutze lokale Testdienste für SMTP und APIs. Produktionsinfrastruktur, DNS und echte Zugänge werden nur mit ausdrücklicher Freigabe verändert.

Arbeite in funktionsfähigen, überprüfbaren Etappen. Beginne mit einem vollständigen Deployment-Durchlauf und führe danach die weiteren Etappen aus. Wenn eine technische Abhängigkeit fehlt, schließe unabhängige Arbeiten ab und dokumentiere die konkret noch offene Prüfung.

| Etappe | Implementierung und Nachweis |
|---|---|
| 1. Release-Verwaltung | PostgreSQL-Anbindung und Django-Migrationen, Domainmodell und Rechte, gehashte scoped Tokens, Upload mit Staging, Revisionshistorie, Direktmodus und Rollback. Liefere eine kleine statische Beispielwebsite und eine kopierbare GitLab-CI-Konfiguration mit frei wählbarem Ausgabeordner. |
| 2. Freigabe und Preview | Eine feste Draft-Domain und höchstens ein aktiver Draft pro Deployment-Ziel, Zugriffsschutz, Freigabe mit überprüfter Revision und Baseline. Teste konkurrierende und wiederholte Uploads. |
| 3. Visueller Review | HTML-Inventar, Desktop- und Mobil-Screenshots, Pixel- und Strukturvergleich, Review-Oberfläche und erwartete Pfade. Weise mit absichtlich geänderter globaler Navigation nach, dass zusätzliche betroffene Seiten erscheinen. |
| 4. Dynamische Funktionen | Versionierte Registry, validierte Konfiguration, Domain-Secrets, Preview-Simulation, `send_mail.v1` und `http_read.v1`. Teste Rechte, Fehlerzustände und Verhalten beim Rollback. |
| 5. LogLynx und Betrieb | Domain-Toggle, gemeinsamer Log-Import, Django-Statistikansicht mit geprüfter Domainberechtigung, Restart- und Backup-Anleitung sowie Beispielkonfiguration für Caddy und systemd. |

### Abnahmekriterien

- Zwei Repositories mit unterschiedlich erzeugten statischen Artefakten deployen unabhängig auf denselben Caddy. Der Token von Domain A kann keine Revision für Domain B hochladen. Ein unvollständiges oder ungültiges Archiv verändert keinen aktiven Stand.
- Eine im Freigabemodus hochgeladene Revision erscheint unter der festen Draft-Domain. Ein zweiter Upload wird dort als neuer aktiver Draft angezeigt. Die Adresse bleibt identisch. Der vorherige Draft bleibt in der Revisionshistorie. Nach der Freigabe zeigt die Draft-Domain den Hinweis auf einen fehlenden Draft.
- Bei einer erwarteten Änderung an `/kontakt/` erscheinen zusätzliche globale Änderungen als unerwartet. Neue und entfernte Seiten, Änderungen nur durch CSS, geänderte Linkziele und fehlgeschlagene Screenshots werden im Review sichtbar.
- Eine Freigabe für einen ersetzten Draft oder eine veraltete Vergleichsbasis scheitert sauber. Ein erfolgreicher Rollback stellt sowohl Dateien als auch die passende Endpunktkonfiguration wieder her. Nach einem Prozessabbruch lässt sich der maßgebliche Live-Stand eindeutig rekonstruieren.
- Eine Vorschau kann beim Formular-Test keine Produktionsmail versenden. Fehlende, fehlerhafte und deaktivierte Secret-Referenzen führen zu klaren Fehlern ohne Ausgabe der Secret-Werte.
- Nur Domains mit aktivierter LogLynx-Erfassung erscheinen mit neuem Traffic. Preview- und Screenshot-Zugriffe verfälschen die Zahlen nicht. Benutzer von Domain A erhalten auch bei direktem Aufruf der Statistik-URL von B keine Daten.
- Django-Migrationen und Integrationstests laufen gegen PostgreSQL. Dokumentiere das lokale Setup sowie Backup und Restore. Halte Testergebnisse, Annahmen und verbleibende Punkte im Abschlussbericht fest.

## Technische Referenzen

- [Caddy Automatic HTTPS](https://caddyserver.com/docs/automatic-https) und [Caddy Access Logging](https://caddyserver.com/docs/caddyfile/directives/log)
- [Playwright Screenshots](https://playwright.dev/docs/screenshots) und [visuelle Vergleiche](https://playwright.dev/docs/test-snapshots)
- [LogLynx und seine OpenAPI-Spezifikation](https://github.com/K0lin/loglynx/blob/main/openapi.yaml)

## KI-Website-Editor

Das [Editorkonzept](docs/AI-Editor.md) ergänzt die bestehende CI um die Bearbeitung
der Website-Quellen vor dem Deployment. Quellcodeübernahme und Release-Freigabe
sind getrennte Rechte. Nach der Freigabe im Portal führt der Hub die Änderung selbst
im Repository zusammen, Benutzer brauchen dafür keinen Git-Zugang. Der Editor bleibt pro Domain standardmäßig deaktiviert.

## Zeitgesteuerte Datenquellen für Template-Websites

Pro Projekt bündelt `.statichub/` das Hugo- oder Template-Manifest, Quelldefinitionen unter `sources/`, lokale Template-Beispiele unter `preview/` und die optionale `uploads.yaml`. Alle Pfade beziehen sich auf die Projektwurzel. Frühere Manifestpfade bleiben lesbar. Das Verzeichnis bleibt privat.

Manifest v2 bindet private JSON-Definitionen aus dem Website-Repository ein. Jede Domain genehmigt die konkrete Quelle einschließlich Parametern, Feldern und Secret-Referenz im Portal. Die Plattform begrenzt erreichbare Hosts. Eine neue Definition bleibt bis zur Zustimmung gesperrt. Der Deployment-Worker ruft freigegebene Quellen bei der Bereitstellung und anschließend zeitgesteuert ab. Der isolierte Renderer sieht ausschließlich projizierte Daten. Der Editor arbeitet offline mit Beispieldaten.

Ein Wechsel des Datenstands darf nur aus dem privaten Original der aktiven Revision mit identischer Rendererfassung und unveränderter Funktionskonfiguration entstehen. Der Worker prüft die Veröffentlichung unter der Domain-Sperre. Gleiche Ausgabe erzeugt keine neue Revision. Im Freigabemodus erfordern automatische Live-Wechsel eine ausdrückliche Domain-Einstellung. Offene Entwürfe bleiben erhalten. Ein Rollback stellt die unveränderte Ausgabe wieder her und pausiert die Aktualisierung. Vertrag und Grenzen stehen unter [Datenquellen](pages/datenquellen.md).

Langfristig können isolierte Serverless-Funktionen weitere Quelltypen bereitstellen. Die Roadmap steht in TODO.md.

## Hugo-Projekte bauen

Ausnahme vom Grundsatz, nur fertige Artefakte zu übernehmen: Ein Upload mit `.statichub/hugo.json` enthält die Quellen eines Hugo-Projekts. StaticHub baut daraus die Website, damit Datenquellen und Ablaufdaten ohne CI wirken. Andere Generatoren bleiben Aufgabe der CI.

Der Bau läuft in einem eigenen Container ohne Netzwerk, Zugangsdaten und Release-Volume, mit festen Argumenten und gesperrten externen Programmen. Eingabe und Ausgabe gelten auf beiden Seiten als nicht vertrauenswürdig und durchlaufen die Prüfungen eines Uploads. Veröffentlicht wird nur die Ausgabe. Hugo-Projekte haben eine eigene Warteschlange, die Reihenfolge je Domain bleibt erhalten. Einmal täglich baut StaticHub den Live-Stand aus demselben Original und denselben Daten neu. Gleiche Ausgabe erzeugt keine Revision, ein Fehler lässt die Website stehen. Hugo-Version und Bauschritte sind an die Revision gebunden. Alte Originale werden bis auf die letzten fünf sowie Live-Stand und Entwurf entfernt und vermerkt. Vertrag und Grenzen stehen unter [Hugo-Projekte](pages/hugo.md).

### ChurchTools

Die Quelle `churchtools.v1` liefert Hugo-Projekten Termine, Beiträge und Bilder. Ohne ausdrückliche Angabe erscheint nur, was ChurchTools öffentlich zeigt, unabhängig von den Rechten des Kontos. Interne Kalender und Gruppen stehen einzeln in der genehmigten Definition, das Portal hebt sie hervor. Gespeichert werden nur festgelegte Felder. Zugangsdaten verlassen den angegebenen Host nie, abgelehnte Anmeldungen wiederholt StaticHub nicht in kurzen Abständen. Fremde Texte werden vor dem Bau entschärft.

## Auslieferungsknoten (Hochverfügbarkeit der Websites)

Optional liefern mehrere Knoten die Websites aus. Der Master behält Portal, API, Vorschau, Datenbank, Worker und die Zertifikatsausstellung. Ohne Knoten ändert sich am Betrieb auf einem Server nichts. Ziel ist, dass veröffentlichte Websites bei einem Ausfall des Masters oder einzelner Knoten erreichbar bleiben. Portal, Deployments und Vorschau sind ausdrücklich nicht hochverfügbar.

- **Verbindung:** Knoten erreichen den Master ausschließlich über ein VPN (WireGuard auf den Hosts). Der Zugang lauscht nur auf der VPN-Adresse. Zusätzlich hat jeder Knoten ein eigenes, gehasht gespeichertes und widerrufbares Token. Knoten kennen sich nicht untereinander.
- **Abgleich:** Jeder Knoten fragt regelmäßig den Sollzustand ab und holt fehlende Dateien anhand ihres SHA-256. Er prüft den Inhalts-Hash des ganzen Artefakts und schaltet erst danach seinen lokalen Live-Zeiger atomar um. Ausgeliefert wird immer von lokaler Platte. Knoten erhalten nur den Live-Stand, nie Entwürfe, Secrets oder Datenbankzugänge. Zwischen Knoten kann der Stand um wenige Sekunden abweichen.
- **Schutz des letzten Stands:** Ein nicht erreichbarer Master, ein unvollständiger Download, eine ungültige Konfiguration oder ein widersprüchlicher Live-Zeiger auf dem Master verändern die laufende Auslieferung nicht. Fehler einer Domain halten die übrigen nicht auf.
- **Zertifikate:** Nur der Master bestellt Zertifikate. Knoten leiten ACME-HTTP-Anfragen über das VPN an ihn weiter und übernehmen Zertifikat und Schlüssel. Das ACME-Konto bleibt auf dem Master. TLS-ALPN ist für Produktionsdomains abgeschaltet, weil diese Prüfung den Master nicht erreicht. Bei einem Ausfall des Masters gelten vorhandene Zertifikate weiter, nur Erneuerungen pausieren.
- **Dynamische Endpunkte:** Knoten reichen `/api/*` an den Master durch und nennen die Revision, die sie gerade ausliefern. Der Master verwendet deren Funktionskonfiguration, sofern sie veröffentlicht ist oder war. Ist er nicht erreichbar, antworten sie mit einem klaren 503, ausgenommen E-Mail-Formulare.
- **Formular-Warteschlange:** Nur `send_mail.v1` wird gepuffert, und nur wenn der Master nicht erreichbar ist. Der Knoten vergibt vor dem ersten Versuch einen Idempotenzschlüssel, prüft Herkunft, Größe, Pflichtfelder und Rate-Limit selbst und speichert die Eingabe mit dem öffentlichen Schlüssel des Masters verschlüsselt, begrenzt nach Größe und Alter. Endgültig abgelehnte Einträge sind im Portal sichtbar. `http_read.v1` wird nicht gepuffert. Mit einem Knoten verlorene, noch nicht zugestellte Einträge sind ein akzeptiertes Restrisiko.
- **Statistik:** Knoten zeichnen nur Domains mit eingeschalteter Statistik auf, ohne Cookies und Zugangsdaten. Der Agent überträgt neue Zugriffe an den Master, der sie nach Domain filtert und LogLynx als zweite Logdatei bereitstellt. Bei einem Ausfall des Masters bleibt die Leseposition stehen. Wiederholungen erkennt LogLynx am Inhalt.
- **Umschaltung bei Ausfall:** Mehrere A-Records, DNS mit Health-Check oder ein TCP-Load-Balancer liegen außerhalb von StaticHub. Master und Knoten bieten dafür dieselbe Prüfadresse.
