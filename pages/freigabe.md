# Freigabemodus und Vorschau

Im **Freigabemodus** geht ein Upload nicht live, sondern wird zum **aktiven Draft**. Erst ein berechtigter Mensch gibt ihn nach Prüfung frei.

## Draft und feste Draft-Adresse

- Jede Domain hat bei der Anlage genau eine zufällig benannte, feste Draft-Adresse, zum Beispiel `d-k7m4qx.preview.example.net`. Sie ändert sich nie.
- Pro Domain gibt es höchstens einen aktiven Draft. Ein neuer Upload ersetzt den bisherigen nur als Zeiger. Die Adresse zeigt ab dann den neuen Stand.
- Ersetzte und verworfene Drafts bleiben in der Revisionshistorie (Status „ersetzt“ beziehungsweise „verworfen“) und werden nie gelöscht.
- Nach Freigabe oder Verwerfen zeigt die Adresse einen Hinweis „Kein Draft vorhanden“, bis ein neuer Draft eintrifft.

## Zugriffsschutz der Vorschau

Die Draft-Adresse ist nur mit einem **Freigabelink** erreichbar. Ohne gültigen Link antwortet sie mit 401 und verrät nichts über den Inhalt.

- Links erzeugen Mitglieder mit dem Recht „Release-Prüfung und Freigabe“ im Portal unter *Vorschau und Freigabe*. Gültigkeit: 1 Stunde bis 30 Tage.
- Ein Link ist an **genau die Draft-Revision** gebunden. Sobald ein neuer Draft kommt, der Draft verworfen oder freigegeben wird, verliert der Link seine Gültigkeit (Status „überholt“). Auch dann bleibt die Adresse gleich, man erzeugt einen neuen Link.
- Links lassen sich jederzeit widerrufen. Gespeichert wird nur ein Hash, der Klartext erscheint einmal nach dem Erzeugen.
- Beim Öffnen setzt die Draft-Domain ein Cookie, das nur für diese Domain gilt.
- Die Vorschau kennt weder Portal noch Django-Admin. Eine angemeldete Admin-Sitzung öffnet sie nicht und wird dort nie gesendet. Produktive Secrets werden in der Vorschau nicht gelesen.
- Antworten tragen `X-Robots-Tag: noindex`, `Cache-Control: no-store` und `Referrer-Policy: no-referrer`.

## Freigabe

Eine Freigabe nennt **ausdrücklich** den geprüften Draft und die Vergleichsbasis (den Live-Stand, gegen den geprüft wurde, oder „kein Live-Stand“). Pro Domain wird serialisiert. Die Freigabe scheitert mit einer klaren Meldung, wenn

- der Draft inzwischen ersetzt wurde,
- sich der Live-Stand seit dem Review geändert hat (auch durch Rollback),
- sich die geprüfte Funktionskonfiguration geändert hat oder
- der visuelle Review die Veröffentlichung sperrt.

Dann ist ein neuer Review nötig. Eine Freigabe schreibt einen Audit-Eintrag mit Benutzer. Ein Rollback ist nur für früher veröffentlichte Revisionen möglich.

## Hinweise zur Revision

Beim Upload wertet StaticHub alle HTML-Dateien aus und zeigt im Draft-Bereich:

- **Canonical-URLs** (`rel=canonical`, `og:url`),
- **absolute Links auf die eigene Domain** – diese führen aus der Vorschau auf die Live-Site, ein unbeabsichtigter Wechsel wird so sichtbar,
- **externe Abhängigkeiten** (Skripte, Bilder, Stylesheets von fremden Hosts).

Interne Links und Assets sollten host-unabhängig sein (`/style.css`, `kontakt/`). Sie bleiben dann automatisch innerhalb der Revision, weil jede Draft-Adresse genau den Webroot dieser Revision ausliefert.

## Betrieb

Draft-Hosts liefert Django aus (nicht Caddy direkt). DNS und Zertifikate siehe [Caddy, TLS und DNS](caddy.md). Für lokale Entwicklung funktioniert `STATICHUB_PREVIEW_DOMAIN=preview.localhost` mit `STATICHUB_PREVIEW_SCHEME=http` und `STATICHUB_PREVIEW_PORT=8000`, weil Browser `*.localhost` auf den eigenen Rechner auflösen.
