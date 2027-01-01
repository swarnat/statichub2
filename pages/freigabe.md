# Freigabemodus und Vorschau

Im **Freigabemodus** geht ein Upload nicht live, sondern wird zum **aktiven Draft**. Erst ein berechtigter Mensch gibt ihn nach Prüfung frei.

Für [Datenquellen](datenquellen.md) kannst du reine Datenänderungen automatisch veröffentlichen lassen. Ein bestehender Draft bleibt erhalten. Prüfe ihn nach einem Live-Wechsel erneut gegen die neue Vergleichsbasis.

## Draft und feste Draft-Adresse

- Jede Domain hat bei der Anlage genau eine zufällig benannte, feste Draft-Adresse, zum Beispiel `d-k7m4qx.preview.example.net`. Sie ändert sich nie.
- Pro Domain gibt es höchstens einen aktiven Draft. Ein neuer Upload ersetzt den bisherigen nur als Zeiger. Die Adresse zeigt ab dann den neuen Stand.
- Ersetzte und verworfene Drafts bleiben in der Revisionshistorie (Status „ersetzt“ beziehungsweise „verworfen“) und werden nie gelöscht.
- Nach Freigabe oder Verwerfen zeigt die Adresse einen Hinweis „Kein Draft vorhanden“, bis ein neuer Draft eintrifft.

## Live-Stand ansehen

Jede Domain hat eine zweite feste Adresse für den veröffentlichten Stand. Sie beginnt mit `l-` statt `d-`, zum Beispiel `l-k7m4qx.preview.example.net`. Damit siehst du die Website auch, solange die Produktionsdomain noch auf einen anderen Server zeigt. DNS und Zertifikat der Produktionsdomain spielen dafür keine Rolle.

- Du findest die Adresse unter **Vorschau und Freigabe**, sobald eine Revision live ist. Das gilt auch für Domains im Direktmodus.
- Es gelten dieselben Zugangsdaten wie für den Draft, auch die Gastzugänge. Der Browser fragt je Adresse einmal nach dem Passwort.
- Die Adresse zeigt immer den aktuellen Live-Stand, auch nach einem Rollback. Vor der ersten Veröffentlichung erscheint „Kein Live-Stand vorhanden“.
- Formulare und andere Funktionen laufen wie in der [Draft-Vorschau](funktionen.md#vorschau) nur als Simulation. Es wird keine E-Mail versendet.
- Die Aufrufe erscheinen nicht in der Statistik.
- Absolute Links auf die Produktionsdomain führen zum bisherigen Server, solange das DNS nicht umgestellt ist.

## Zugriffsschutz der Vorschau

Öffne im Portal die Domain. Mitglieder mit Freigaberecht und Plattform-Admins sehen unter **Vorschau und Freigabe** die festen Adressen von Draft (im Portal **Entwurf**) und Live-Stand, soweit vorhanden, den Benutzernamen `preview` und das verdeckte Passwort, das du anzeigen oder kopieren kannst. Bei einem aktiven Draft stehen die Angaben auch unter **Revisionen**. Öffne den Link und trage beide Werte im Anmeldedialog des Browsers ein. Das Passwort gilt je Domain und bleibt bei jedem neuen Draft gleich. Alle Prüfer der Domain nutzen dasselbe Passwort. Es ändert sich, wenn du es erneuerst oder der Django-Schlüssel wechselt.

!!! warning "Bekanntes Passwort bleibt gültig"
    Ein Rechteentzug im Portal sperrt ein bereits bekanntes Vorschaupasswort nicht. Klicke danach unter **Vorschau und Freigabe** auf **Passwort erneuern**. Das bisherige Passwort ist sofort ungültig, Gastzugänge bleiben bestehen. Teile den übrigen Prüfern mit, dass sie im Portal das neue Passwort finden. Gib externen Personen deshalb einen eigenen Gastzugang. Diesen kannst du einzeln widerrufen.

Die Vorschau verlangt HTTP Basic Auth für HTML, Assets und die Vorschau-API. Verwende außerhalb der lokalen Entwicklung ausschließlich HTTPS. Ohne aktiven Draft oder Live-Stand bleibt auf der jeweiligen Adresse ein neutraler Hinweis öffentlich sichtbar.

### Gastzugänge

- Unter **Vorschau und Freigabe** kannst du für beide Adressen einen Gastzugang erzeugen. Er gilt eine Stunde bis 30 Tage oder unbegrenzt bis zum Widerruf. Das geht auch, bevor der erste Draft vorliegt. Teile dem Gast die passende Adresse, den Benutzernamen `guest` und das einmal angezeigte Gastpasswort mit. In der Datenbank bleibt nur dessen Hash mit kurzem Erkennungspräfix.
- Jeder Gastzugang ist einzeln widerrufbar und gilt für alle Drafts und den Live-Stand der Domain, auch nach einer Freigabe oder dem Verwerfen. Widerrufe unbegrenzte Zugänge, sobald sie nicht mehr gebraucht werden. Ein privates Browserfenster erleichtert den Wechsel zwischen Benutzern.
- Beim Update auf domainweite Zugänge ändert sich das Vorschaupasswort einmalig. Gastzugänge des aktiven Drafts laufen bis zu ihrem Ablaufdatum weiter und gelten dann auch für folgende Drafts. Gastzugänge ersetzter Drafts werden widerrufen. Frühere Freigabelinks und Vorschau-Cookies bleiben wirkungslos.

- Die Vorschau kennt weder Portal noch Django-Admin. Eine angemeldete Admin-Sitzung öffnet sie nicht und wird dort nie gesendet. Produktive Secrets werden in der Vorschau nicht gelesen.
- Antworten tragen `X-Robots-Tag: noindex`, `Cache-Control: no-store` und `Referrer-Policy: no-referrer`.

## Freigabe

Eine Freigabe nennt **ausdrücklich** den geprüften Draft und die Vergleichsbasis (den Live-Stand, gegen den geprüft wurde, oder „kein Live-Stand“). Pro Domain wird serialisiert. Die Freigabe scheitert mit einer klaren Meldung, wenn

- der Draft inzwischen ersetzt wurde,
- sich der Live-Stand seit dem Review geändert hat (auch durch Rollback),
- sich die geprüfte Funktionskonfiguration geändert hat oder
- der aktivierte visuelle Review die Veröffentlichung sperrt. Slim unterstützt die manuelle Freigabe ohne visuellen Vergleich.

Bei einer geänderten Funktionskonfiguration kannst du unter [Funktionen → Konfiguration übernehmen](funktionen.md#konfiguration-ohne-upload-ubernehmen) die Dateien des Drafts weiterverwenden. Der neue Draft erhält eine eigene Prüfung. Die Vorschauzugänge bleiben gleich. Eine Freigabe schreibt einen Audit-Eintrag mit Benutzer. Ein Rollback ist nur für früher veröffentlichte Revisionen möglich.

## Hinweise zur Revision

Beim Upload wertet StaticHub alle HTML-Dateien aus und zeigt unter **Vorschau und Freigabe**:

- **Canonical-URLs** (`rel=canonical`, `og:url`), je Seite und Ziel einmal,
- **absolute Links auf die eigene Domain** – diese führen aus der Vorschau auf die Live-Site, ein unbeabsichtigter Wechsel wird so sichtbar,
- **externe Abhängigkeiten** (Skripte, Bilder, Stylesheets von fremden Hosts).

Interne Links und Assets sollten host-unabhängig sein (`/style.css`, `kontakt/`). Sie bleiben dann automatisch innerhalb der Revision, weil jede Draft-Adresse genau den Webroot dieser Revision ausliefert.

Die Vorschau erkennt die üblichen Webformate anhand der Dateiendung, auch WebP-Bilder und Webschriften. Ein direkt geöffnetes Bild erscheint im Browser. Dateien mit unbekannter Endung bietet der Browser zum Herunterladen an.

## Betrieb

Beide Vorschauadressen liefert Django aus (nicht Caddy direkt). DNS und Zertifikate siehe [Caddy, TLS und DNS](caddy.md). Für lokale Entwicklung funktioniert `STATICHUB_PREVIEW_DOMAIN=preview.localhost` mit `STATICHUB_PREVIEW_SCHEME=http` und `STATICHUB_PREVIEW_PORT=8000`, weil Browser `*.localhost` auf den eigenen Rechner auflösen.
