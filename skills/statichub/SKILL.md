---
name: statichub
description: Add and configure websites on StaticHub, the self-hosted deployment server for static sites (swarnat/statichub2, statichub-deploy, STATICHUB_TOKEN). Use when asked to publish a site or repository with StaticHub, to set up or fix its CI upload, or to configure StaticHub templates, data sources, contact forms and API endpoints, previews and approval, statistics, or the upload folders of its KI-Editor.
---

# StaticHub

StaticHub serves many static websites from one server. The CI of each project builds the site and uploads the finished files. Only template and Hugo projects can be built by StaticHub itself. Every upload becomes an unchangeable revision that goes live at once (`Direktmodus`) or waits as a draft for a person (`Freigabemodus`). Portal labels are German and quoted here as shown.

## Where to look things up

This file is the overview. Read the matching page **before configuring a feature for the first time** and do not guess fields.

- For you: `https://raw.githubusercontent.com/swarnat/statichub2/main/pages/<page>.md`
- For people: `https://swarnat.github.io/statichub2/<page>/`
- Lines such as `--8<-- "file"` in the raw text are includes. Find them under `https://raw.githubusercontent.com/swarnat/statichub2/main/`, in `examples/`, `examples/template-site/` or `deploy/client/`.

Inside a checkout of `statichub2`, read `pages/` directly.

## What is possible

| Need | Use | Set up in | `<page>` |
| --- | --- | --- | --- |
| Publish HTML from any generator | CI upload | Repository | `ci`, `deployment` |
| Check before publishing | `Freigabemodus`, password-protected preview, guest access | Portal | `freigabe` |
| Compare screenshots of draft and live | Visual review | Automatic in `Freigabemodus` | `review` |
| Go back to an older revision | `Live schalten` in the revision list | Portal | `portal` |
| Shared header or footer without a generator | `statichub.templates.json`, version 1 | Repository | `templates` |
| Data from an API as static HTML, refreshed on a schedule | Manifest version 2 with `sources` | Repository, then approval in the portal | `datenquellen` |
| Hugo project built by StaticHub, rebuilt every night and after data changes | `statichub.hugo.json` | Repository | `hugo` |
| Events, posts and images from ChurchTools in a Hugo site | `churchtools.v1` in `statichub.hugo.json` | Repository, then approval in the portal | `churchtools` |
| Contact form by email | `send_mail.v1` | Portal | `funktionen` |
| Read an external API at request time | `http_read.v1` | Portal | `funktionen` |
| API tokens and SMTP access | `Secrets`, `SMTP-Provider` | Portal | `funktionen` |
| Visitor numbers | `Statistik` | Portal | `statistik` |
| Let people edit the site with AI | `KI-Editor` with source repository | Django admin | `editor` |

Review, functions, statistics, Hugo builds and editor are optional services of the installation. If a tab is missing in the portal, ask the platform admin (`setup`).

**Not possible:** server-side code (PHP, Node), a database, `.htaccess`, own redirect or header rules, a custom 404 page, a fallback to `index.html` for client-side routes, file uploads through forms.

## Who does what

You prepare the repository. **A platform admin** creates domains, tokens, members and settings in the portal. There is no API for this and a deploy token can only upload. Hand over exact steps instead of trying to work around it.

Never ask for the deploy token in the chat, and never write it to a file, a command line or a log. People enter it into the CI themselves. The same goes for passwords and API keys.

## Adding a site

### 1. Collect the facts

Read the repository first: generator, build command, output folder, main branch, existing CI. If `.gitmodules` exists, run `git submodule update --init --recursive` first, otherwise the theme with its layouts and shortcodes is missing. Then ask only for what is missing:

- Address of the upload API, for example `https://api.example.com` (host only, no path)
- Hostname of the website, for example `www.example.org`
- `Freigabemodus` or `Direktmodus`. Recommend `Freigabemodus` for the first release.
- Forms or external data, if the site has any

### 2. Hand over the portal steps

Give the platform admin this list with the real values filled in:

1. Point an A record for the hostname to the StaticHub server. HTTPS certificates are then issued automatically. An existing website stops being reachable at that moment, so for a move test on another hostname first.
2. Create the domain in the portal: hostname without `https://`, choose the mode. Until the first release it shows a placeholder page. If its DNS still points to another server, clear `HTTPS-Zertifikat anfordern` and set it again in `Einstellungen` after the DNS change, see `caddy`.
3. Create a token under `Deploy-Tokens`. The value is shown **once**. Each domain has its own token, and the token alone decides where an upload goes.
4. Store it in the CI as the secret `STATICHUB_TOKEN`, limited to the protected main branch. On GitHub, create the environment `production` first. Then `gh secret set STATICHUB_TOKEN --env production` asks for the value without showing it.
5. Add members and their rights if others should approve, see statistics or configure functions.

Details: `portal`, `caddy` (DNS and TLS).

### 3. Check the output

- `index.html` lies directly in the output folder, not in a subfolder.
- **Every file in the folder becomes public**, including hidden files. No sources, `.env` or backups.
- No symlinks or special files. Default limits: 200 MiB per archive and per file, 1 GiB unpacked, 20,000 files.
- `/kontakt/` needs `kontakt/index.html`. `/kontakt` does not find `kontakt.html`.
- `/api/` belongs to StaticHub. Files there are never served.
- Use links without a host (`/style.css`, `/kontakt/`). Absolute links to the own domain lead from the preview to the live site.
- Without a manifest `{{...}}` is delivered literally. Never upload a template project without its `statichub.templates.json`: its private folders would become public.

### 4. Add the CI job

GitHub Actions, `.github/workflows/statichub.yml`. Replace the API host, the branch, the build steps and `dist/`:

```yaml
name: StaticHub
on:
  push:
    branches: [main]
permissions:
  contents: read
concurrency:
  group: statichub-production
  cancel-in-progress: false

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: actions/setup-node@v7
        with:
          node-version: 24
      - run: npm ci && npm run build
      - uses: actions/upload-artifact@v7
        with:
          name: website
          path: dist/
          include-hidden-files: true
          if-no-files-found: error
          retention-days: 1

  deploy:
    needs: build
    runs-on: ubuntu-latest
    environment: production
    steps:
      - uses: actions/download-artifact@v8
        with:
          name: website
          path: webroot/
      - name: StaticHub
        run: |
          docker run --rm -e STATICHUB_TOKEN -e DEPLOY_COMMIT -e DEPLOY_RUN \
            -e STATICHUB_URL=https://api.example.com \
            -v "$PWD/webroot:/work/dist:ro" swarnat/statichub:deploy-1
        env:
          STATICHUB_TOKEN: ${{ secrets.STATICHUB_TOKEN }}
          DEPLOY_COMMIT: ${{ github.sha }}
          DEPLOY_RUN: ${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}
```

- **Hugo:** replace the Node steps with a pinned Hugo extended and `hugo --gc --minify --destination dist`. Add `submodules: recursive` to the checkout if the theme is a submodule. If the KI-Editor will be used, take Hugo 0.152.2, the version it builds with. If the site needs a data source or content that expires by date, upload the project itself with `statichub.hugo.json` instead of the output, see `hugo`.
- **Plain HTML:** copy only the public files to `dist/` in the build job.
- **Template project:** upload the complete project with the manifest at the root, that is `statichub.templates.json`, `_pages`, `_includes`, `_data` and `public`.
- **GitLab:** copy `examples/gitlab-ci.yml`. The job image `swarnat/statichub:deploy-1` provides the command `statichub-deploy dist`.
- **Other systems, or no Docker:** `ci` has ready examples for more than a dozen, `deployment` shows plain curl. After HTTP 202 a curl job must also poll `status_url`, because processing can still fail.
- **Several sites in one repository:** one deploy job and one token per domain.

With an existing pipeline, add only the deploy job and reuse its build artifact. Pull requests and forks must not get the token.

### 5. Release and check

Pushing to the main branch deploys, and in `Direktmodus` that is live at once. Get the user's agreement before the push, and make sure the secret exists.

| Job output | Meaning |
| --- | --- |
| `Revision 42 – live` | Published. Open the site and check it. |
| `Revision 42 – draft_or_superseded` | A person opens the domain in the portal, checks the preview with the login shown there, and approves it. |
| HTTP 401 | Token missing, revoked or not available to this branch |
| HTTP 409 | Same `DEPLOY_RUN` with different files. Start a new pipeline. |
| HTTP 413 / 507 | Archive too large / queue full or too little disk space |
| `Deployment fehlgeschlagen: …` | Archive or template error, see `deployment` and `templates` |

A green job in `Freigabemodus` does not mean the site is live. Report it that way.

## Configuration

### Contact form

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

### Templates and data sources

`statichub.templates.json` at the project root switches the renderer on. Start from a tested example: `examples/template-site/` (version 1) or `examples/gottesdienste/` (version 2 with a scheduled API). Only the listed pages and `public/` are published. The syntax is a small subset of Go templates, so read `templates` first.

For a data source, the platform admin allows the API host, and a person with the functions right checks the definition under `Datenquellen` and chooses `Quelle freigeben`. The first upload stops before that on purpose; repeat it afterwards. The repository holds only the **name** of a secret. For ChurchTools start from `examples/churchtools/`. Everything this source returns becomes public, so add numbers under `internal` only when the user asks for exactly these calendars or groups.

### KI-Editor

A platform admin connects the Git repository in the Django admin, see `editor`. In the repository you can define the folders for uploads, in `.statichub/uploads.yaml` inside the project directory:

```yaml
folders:
  - title: Bilder für Inhaltsseiten
    path: assets/images
  - title: Dokumente
    path: static/downloads
```

Hugo allows folders below `static/` or `assets/` (not `static/assets/`), template projects below `public/`, other sites any folder. After a change the admin repeats `Git-Lesezugriff und Website-Verzeichnis prüfen`. The CI must send the full commit ID as `DEPLOY_COMMIT`, as in the job above.

## Finish with

1. What you changed in the repository, and how you checked the build.
2. The open portal steps with real values, in order.
3. Links to the pages for people that match these steps.
4. What has not been tested, for example the first upload or sending mail.
