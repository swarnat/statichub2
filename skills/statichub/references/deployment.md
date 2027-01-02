# Deploy a website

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
- **Treat every file in a finished webroot as public**, including hidden files. Keep `.statichub/` outside a finished webroot. No sources, `.env` or backups.
- No symlinks or special files. Default limits: 200 MiB per archive and per file, 1 GiB unpacked, 20,000 files.
- `/kontakt/` needs `kontakt/index.html`. `/kontakt` does not find `kontakt.html`.
- `/api/` belongs to StaticHub. Files there are never served.
- Use links without a host (`/style.css`, `/kontakt/`). Absolute links to the own domain lead from the preview to the live site.
- Without a manifest `{{...}}` is delivered literally. Never upload a template project without its `.statichub/templates.json`: its private folders would become public.

For source uploads, explicitly include the hidden `.statichub/` directory in every CI handoff. Check the expected manifest in the downloaded artifact before uploading. A shell glob like `*` skips it. Package only website inputs. See the Hugo build job in `hugo` for source projects.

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

- **Hugo:** replace the Node steps with a pinned Hugo extended and `hugo --gc --minify --destination dist`. Add `submodules: recursive` to the checkout if the theme is a submodule. If the KI-Editor will be used, take Hugo 0.152.2, the version it builds with. If the site needs a data source or content that expires by date, upload the project itself with `.statichub/hugo.json` instead of the output, see `hugo`.
- **Plain HTML:** copy only the public files to `dist/` in the build job.
- **Template project:** upload the complete project including the hidden `.statichub/` folder with `templates.json`, `_pages`, `_includes`, `_data` and `public`.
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
