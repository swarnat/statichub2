# Scheduled data for a static website

Use this when the site needs fresh data without running CI on each change. StaticHub fetches the data on the server, builds static pages and keeps the last successful website available if a fetch fails. For a request made by each visitor, see the `http_read.v1` endpoint in `funktionen` instead.

## Choose a build

- **Hugo** needs the standard installation with profiles `hugo` and `funktionen`. Upload the complete project including themes. Use `.statichub/hugo.json` version 1. Hugo runs offline. Its normal config, layouts and local sample data stay in their Hugo locations.
- **StaticHub templates** need `funktionen` or the Slim `functions` worker. Use `.statichub/templates.json` version 2 with the existing `pages` map. Keep site content in `_data/site.json`. See `examples/gottesdienste/` for a working project.
- A prebuilt HTML folder cannot refresh itself. Confirm the build choice before converting an existing site.

## Wire a source into the project

Paths start at the website project root, even inside a manifest. For Hugo, put this in `.statichub/hugo.json`:

```json
{"version": 1, "sources": {"events": ".statichub/sources/events.json"}}
```

For templates, use this structure with your own pages:

```json
{"version": 2, "pages": {"index.html": {}}, "sources": {"events": ".statichub/sources/events.json"}}
```

For an HTTPS API returning `{"data":{"events":[{"title":"Concert","date":"2027-01-03"}]}}`, create `.statichub/sources/events.json`:

```json
{
  "type": "http.v1",
  "url": "https://api.example.org/events",
  "interval": "1h",
  "select": "data.events",
  "fields": ["title", "date"],
  "preview_file": ".statichub/preview/events.json"
}
```

Use the actual response shape. Omit `select` for a top-level list. Each selected field must exist and be scalar. Select only publishable data. Intervals range from 5 minutes to 30 days. For a bearer token add `token_secret` with the secret name only.

- Templates iterate over `{{range .Data.events}}{{.title}}{{end}}`. Save a sample API response in the referenced preview file for offline editor comparisons.
- Hugo reads the projected list via `.Site.Data.events`. Supply a local sample list in `data/events.json` and omit `preview_file`. StaticHub replaces the sample for the build.
- For ChurchTools use its own definition and output names from the ChurchTools reference.

## Release and verify

1. Have the administrator allow the host in `STATICHUB_HTTP_ALLOWED_HOSTS` and store any required secret under `Funktionen → Secrets` for production. Keep credentials out of Git and URLs.
2. Upload the source project including `.statichub/`. A new or changed definition stops the first upload pending approval. A person with function rights reviews the fields, URL and secret names in `Datenquellen`, selects `Quelle freigeben` and repeats the upload.
3. Check rendered pages and confirm the manifest and definition return 404. Change a test record, choose `Jetzt aktualisieren` and verify the resulting revision. Identical output creates no revision. Check the draft in approval mode. Automatic publication needs explicit permission there.
4. If refresh stops after a rollback, check the pause in the portal. A renderer version change requires a fresh upload.

See `datenquellen` and `hugo` for limits and examples.
