# ChurchTools for Hugo

Use the release procedure in the data sources reference. Start with `examples/churchtools/`. Use the real HTTPS host without a path. Public calendars and public posts need no account.

In `.statichub/hugo.json`:

```json
{"version": 1, "sources": {"churchtools": ".statichub/sources/churchtools.json"}}
```

In `.statichub/sources/churchtools.json`:

```json
{
  "type": "churchtools.v1",
  "url": "https://gemeinde.church.tools",
  "interval": "1h",
  "months": 4,
  "posts": 50,
  "lists": {"gottesdienste": {"title": ["gottesdienst"]}}
}
```

Read `.Site.Data.termine`, `.Site.Data.neuigkeiten` and the filtered `.Site.Data.gottesdienste` in layouts. Keep local samples under `data/`. Use `resources.Get` for imported images under `assets/churchtools/`. See `churchtools` for field names and list filters.

Only add `auth` for requested private sources. Prefer `{"token_secret":"CHURCHTOOLS_TOKEN"}` with a dedicated account. Use a token for two-factor accounts. After rejected credentials, correct the secret in the portal. Repeated uploads do not clear the 24-hour pause.

Authentication alone leaves internal content hidden. Only include explicitly authorized IDs under `internal.calendars` or `internal.groups`. **Approving a group publishes even its members-only posts.** Check public and private examples separately on a test domain. A group or calendar that the account cannot read must stop the fetch.
