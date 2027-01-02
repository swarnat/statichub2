# KI-Editor

A platform admin connects the Git repository in the Django admin, see `editor`. In the repository you can define the folders for uploads, in `.statichub/uploads.yaml` inside the project directory:

```yaml
folders:
  - title: Bilder für Inhaltsseiten
    path: assets/images
  - title: Dokumente
    path: static/downloads
```

Hugo allows folders below `static/` or `assets/` (not `static/assets/`), template projects below `public/`, other sites any folder. After a change the admin repeats `Git-Lesezugriff und Website-Verzeichnis prüfen`. The CI must send the full commit ID as `DEPLOY_COMMIT`, as in the job above.
