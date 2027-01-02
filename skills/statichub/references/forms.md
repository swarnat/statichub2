# Contact form

A person with the right `Funktionskonfiguration` pastes this under `Funktionen` → `routes.yaml importieren`. A `routes.yaml` in the upload is ignored.

```yaml
version: 1
profiles:
  kontakt:
    sender: noreply@example.org
    recipients: [info@example.org]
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
      redirect_to: /danke/
```

```html
<form method="post" action="/api/contact">
  <label>Name <input name="name"></label>
  <label>E-Mail <input name="email" type="email" required></label>
  <label>Nachricht <textarea name="message" required></textarea></label>
  <button>Senden</button>
</form>
```

Unknown fields are rejected, so every `name` in the form must be listed in `fields`. Create the page behind `redirect_to`. The sender must be allowed by the mail server. The preview only simulates sending.

Portal settings take effect with the next upload or with `Konfiguration übernehmen`. Changed secrets take effect at once.
