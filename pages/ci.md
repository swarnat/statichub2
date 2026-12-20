# CI/CD mit StaticHub

Am Ende einer erfolgreichen Pipeline lädt die CI die **fertige Website** an `https://api.example.com/api/v1/deployments/` hoch. Welches Projekt das Archiv erhält, bestimmt ausschließlich das Deploy-Token. Im Freigabemodus entsteht ein Draft, im Direktmodus kann die Website sofort live gehen.

| Ausgangspunkt | Passendes Beispiel |
|---|---|
| Neue Pipeline mit Build und Übergabe des Artefakts | [GitHub Actions](#github-actions), [GitLab CI/CD](#gitlab-cicd) |
| Fertiger Webroot oder vorhandene Pipeline | [Bitbucket](#bitbucket-pipelines), [Azure](#azure-pipelines), [CircleCI](#circleci), [Jenkins](#jenkins), [Buildkite](#buildkite), [Travis CI](#travis-ci) |
| Eigene CI-Infrastruktur | [Gitea und Forgejo](#gitea-und-forgejo-actions), [Woodpecker](#woodpecker-ci), [Drone](#drone-ci), [TeamCity](#teamcity), [Bamboo](#bamboo) |
| Cloud-Builds | [AWS CodeBuild](#aws-codebuild), [Google Cloud Build](#google-cloud-build) |
| Weitere Build-Dienste | [Codemagic](#codemagic), [Bitrise](#bitrise), [Semaphore](#semaphore) |
| Andere Systeme | [Linux und macOS](#linux-und-macos), [Windows](#windows) |

## Einmal pro Repository

1. Im [Portal](portal.md#deploy-tokens) für die gewünschte Domain ein Deploy-Token erzeugen lassen. Den einmalig angezeigten Wert als geschütztes Secret `STATICHUB_TOKEN` bei der CI hinterlegen. Für eine zweite Domain ein eigenes Secret verwenden.
2. Den folgenden Python-Block im Website-Repository als **`ci/statichub.py`** speichern. Er braucht nur Python 3.11 oder neuer. Ersetze den Beispielhost `api.example.com` im Skript durch deinen API-Host. Die öffentliche Website und die Preview-Adresse gehören hier nicht hinein.
3. Einen der folgenden Pipeline-Blöcke kopieren. Die Beispiele verwenden `main` und `dist/`. Passe beides bei Bedarf an. Der angegebene Ordner enthält nur öffentliche Dateien, etwa `index.html`, `assets/` und `.well-known/`. Der Ordnername selbst landet nicht im ZIP.

!!! warning "Zugangsdaten schützen"
    Begrenze das Secret beim Anbieter auf vertrauenswürdige Deployments vom geschützten Hauptbranch. Verweigere Zugriff für Pull Requests, Forks und fremde Builds. Ein Branch-Filter in der YAML-Datei allein schützt kein Secret vor geändertem Pipeline-Code. Gib das Token möglichst nur dem Upload-Schritt. Prüfe den Webroot einschließlich versteckter Dateien auf private Inhalte.

### Gemeinsames Upload-Skript

```python
import hashlib
import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

HOST = "api.example.com"
API = "/api/v1/deployments/"
token = os.environ.get("STATICHUB_TOKEN", "").strip()
if not token:
    sys.exit("STATICHUB_TOKEN fehlt")
if len(sys.argv) != 2:
    sys.exit("Aufruf: python3 ci/statichub.py dist")
root = Path(sys.argv[1])
if not root.is_dir() or root.is_symlink() or root.resolve() == Path.cwd():
    sys.exit("Separaten Ausgabeordner angeben")


def request(method, path, body=None, **headers):
    conn = http.client.HTTPSConnection(HOST, timeout=120 if body else 20)
    try:
        headers["Authorization"] = "Bearer " + token
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        if response.status not in ((200, 201, 202) if method == "POST" else (200,)):
            sys.exit(f"{method} {path} fehlgeschlagen (HTTP {response.status})")
        return response.status, json.load(response)
    finally:
        conn.close()


with tempfile.TemporaryFile() as archive:
    with zipfile.ZipFile(archive, "w") as site:
        for path in sorted(root.rglob("*")):
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                sys.exit(f"Unzulässiger Eintrag: {path}")
            if path.is_file():
                info = zipfile.ZipInfo(path.relative_to(root).as_posix())
                info.compress_type = zipfile.ZIP_DEFLATED
                with path.open("rb") as src, site.open(info, "w") as dst:
                    shutil.copyfileobj(src, dst)
        if not site.namelist():
            sys.exit("Leerer Ausgabeordner")
    size = archive.tell()
    archive.seek(0)
    digest = hashlib.file_digest(archive, "sha256").hexdigest()
    archive.seek(0)
    run = os.getenv("DEPLOY_RUN") or str(uuid.uuid4())
    print("Deployment", run, flush=True)
    code, data = request(
        "POST",
        API,
        archive,
        **{
            "Content-Type": "application/octet-stream",
            "Content-Length": str(size),
            "Idempotency-Key": hashlib.sha256(run.encode()).hexdigest(),
            "X-StaticHub-SHA256": digest,
            "X-StaticHub-Commit": os.getenv("DEPLOY_COMMIT", ""),
            "X-StaticHub-Pipeline": run,
        },
    )

if code == 202:
    path = data["status_url"]
    if not re.fullmatch(API + r"[0-9a-f-]{36}/", path):
        sys.exit("Unerwartete Statusadresse")
    print("Status:", "https://" + HOST + path, flush=True)
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        _, data = request("GET", path)
        if data["status"] == "completed":
            break
        if data["status"] not in ("queued", "running"):
            sys.exit(f"Deployment fehlgeschlagen: {data.get('error', data['status'])}")
        time.sleep(2)
    else:
        sys.exit("Zeitlimit erreicht. Auftrag im Portal prüfen.")
if type(data.get("revision")) is not int or data["revision"] < 1:
    sys.exit("Keine gültige Revisionsnummer")
print("Revision", data["revision"], "–", data["state"])
```

Der Upload nutzt den kompletten ZIP-Inhalt als Request-Body. Die API prüft SHA-256. Das Skript folgt keinen Weiterleitungen und fragt den Status ausschließlich beim eingestellten Host ab. Ein HTTP 202 bestätigt nur die Annahme. Der Job wartet bis zu zehn Minuten zuzüglich der letzten Anfrage. Bei synchroner Verarbeitung wertet er die Antwort direkt aus.

`DEPLOY_RUN` ist eine eindeutige Kennung pro Pipeline und Deployment-Ziel. Bei einer Wiederholung mit derselben Kennung erwartet StaticHub ein bytegleiches Archiv. Ohne Kennung erzeugt das Skript pro Aufruf eine UUID. `DEPLOY_COMMIT` ist optional. Beide Werte sind sichtbar und dürfen keine Secrets enthalten.

## GitHub Actions

Datei **`.github/workflows/statichub.yml`**. Unter *Settings → Environments* die Umgebung `production` auf `main` beschränken und dort das [Actions-Secret](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets) anlegen. Das Beispiel baut ein npm-Projekt mit `package-lock.json`. Für andere Generatoren den Build-Schritt und den Artefaktpfad anpassen. Nur der letzte Schritt bekommt das Token.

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
      - uses: actions/checkout@v6
        with:
          persist-credentials: false
      - uses: actions/setup-node@v6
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
      - uses: actions/checkout@v6
        with:
          persist-credentials: false
      - uses: actions/download-artifact@v8
        with:
          name: website
          path: webroot/
      - run: python3 ci/statichub.py webroot
        env:
          STATICHUB_TOKEN: ${{ secrets.STATICHUB_TOKEN }}
          DEPLOY_COMMIT: ${{ github.sha }}
          DEPLOY_RUN: ${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}
```

## GitLab CI/CD

Datei **`.gitlab-ci.yml`**. Unter *Settings → CI/CD → Variables* eine maskierte, geschützte [Variable](https://docs.gitlab.com/ci/variables/) mit Umgebung `production` hinterlegen und den Standardbranch schützen. Der Deploy-Job übernimmt nur das [Artefakt des Build-Jobs](https://docs.gitlab.com/ci/yaml/needs/). Bei einer bestehenden Pipeline die Stages zusammenführen.

```yaml
stages: [build, deploy]

build:
  stage: build
  image: node:24-bookworm
  script:
    - npm ci
    - npm run build
  artifacts:
    paths: [dist/]
    expire_in: 1 day

deploy:
  stage: deploy
  image: python:3.13-slim
  needs: [build]
  environment: production
  resource_group: statichub-production
  rules:
    - if: '$CI_PIPELINE_SOURCE == "push" && $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH'
  script:
    - export DEPLOY_COMMIT="$CI_COMMIT_SHA" DEPLOY_RUN="$CI_PIPELINE_URL"
    - python3 ci/statichub.py dist
```

## Weitere Plattformen

Die folgenden Beispiele starten mit einer fertigen Website in `dist/`. Für einen ersten Test kannst du `dist/index.html` mit einem kurzen Text einchecken. Bei einem separaten Build muss dessen Artefakt vor dem Aufruf im Deployment-Job bereitliegen. Ein neuer Runner übernimmt das Arbeitsverzeichnis des vorherigen Jobs üblicherweise nicht. Das Skript bleibt im Repository außerhalb des Webroots.

### Bitbucket Pipelines

**`bitbucket-pipelines.yml`**. In der Deployment-Umgebung `production` eine [gesicherte Variable](https://support.atlassian.com/bitbucket-cloud/docs/variables-and-secrets/) anlegen. Bei Bedarf den Namen der Umgebung anpassen.

```yaml
image: python:3.13-slim
pipelines:
  branches:
    main:
      - step:
          name: StaticHub
          deployment: production
          script:
            - export DEPLOY_COMMIT="$BITBUCKET_COMMIT"
            - export DEPLOY_RUN="$BITBUCKET_REPO_FULL_NAME-$BITBUCKET_BUILD_NUMBER"
            - python3 ci/statichub.py dist
```

### Azure Pipelines

**`azure-pipelines.yml`**. Im Pipeline-Editor `STATICHUB_TOKEN` als geheime Variable speichern. Über `env` wird sie nur dem Upload-Schritt zugeordnet. Die [Bedingung](https://learn.microsoft.com/en-us/azure/devops/pipelines/process/conditions) prüft den vollständigen Branch-Namen.

```yaml
trigger:
  branches:
    include: [main]
pr: none
pool:
  vmImage: ubuntu-latest
steps:
  - checkout: self
  - script: python3 ci/statichub.py dist
    displayName: StaticHub
    condition: and(succeeded(), eq(variables['Build.SourceBranch'], 'refs/heads/main'))
    env:
      STATICHUB_TOKEN: $(STATICHUB_TOKEN)
      DEPLOY_COMMIT: $(Build.SourceVersion)
      DEPLOY_RUN: $(System.TeamProjectId)-$(Build.BuildId)
```

### CircleCI

**`.circleci/config.yml`**. Einen [Context](https://circleci.com/docs/guides/security/contexts/) namens `statichub-production` mit dem Token erstellen und auf das Projekt und den Hauptbranch einschränken.

```yaml
version: 2.1
jobs:
  deploy:
    docker:
      - image: cimg/python:3.13
    steps:
      - checkout
      - run: |
          export DEPLOY_COMMIT="$CIRCLE_SHA1" DEPLOY_RUN="$CIRCLE_WORKFLOW_ID"
          python3 ci/statichub.py dist
workflows:
  website:
    jobs:
      - deploy:
          context: statichub-production
          filters:
            branches:
              only: main
```

### Jenkins

**`Jenkinsfile`** für eine Multibranch-Pipeline mit Linux-Agent und Python. Ein [Secret Text Credential](https://www.jenkins.io/doc/book/pipeline/jenkinsfile/#handling-credentials) mit der ID `statichub-production` im geschützten Deployment-Ordner anlegen. Jenkins checkt das Repository standardmäßig aus.

```groovy
pipeline {
    agent any
    options { disableConcurrentBuilds() }
    stages {
        stage('StaticHub') {
            when { branch 'main' }
            steps {
                withCredentials([string(credentialsId: 'statichub-production',
                                        variable: 'STATICHUB_TOKEN')]) {
                    sh '''
                        set +x
                        export DEPLOY_COMMIT="$GIT_COMMIT" DEPLOY_RUN="$BUILD_URL"
                        python3 ci/statichub.py dist
                    '''
                }
            }
        }
    }
}
```

### Buildkite

**`.buildkite/pipeline.yml`**. Das [Buildkite-Secret](https://buildkite.com/docs/pipelines/security/secrets/buildkite-secrets) für den Deployment-Agenten freigeben. Die doppelten Dollarzeichen verschieben die Auswertung bis zur Ausführung des Jobs.

```yaml
steps:
  - label: StaticHub
    if: build.branch == "main" && build.pull_request.id == null
    secrets:
      - STATICHUB_TOKEN
    command: |
      export DEPLOY_COMMIT="$$BUILDKITE_COMMIT" DEPLOY_RUN="$$BUILDKITE_BUILD_URL"
      python3 ci/statichub.py dist
```

### Travis CI

**`.travis.yml`**. Das Token in den [Repository-Einstellungen](https://docs.travis-ci.com/user/environment-variables/) ohne Ausgabe im Log speichern. Dieses eigenständige Beispiel auf ein vertrauenswürdiges Deployment-Repository beschränken.

```yaml
language: python
python: "3.11"
if: branch = main AND type = push
install: skip
script:
  - export DEPLOY_COMMIT="$TRAVIS_COMMIT" DEPLOY_RUN="$TRAVIS_REPO_SLUG-$TRAVIS_BUILD_ID"
  - python3 ci/statichub.py dist
```

### Gitea und Forgejo Actions

**`.gitea/workflows/statichub.yml`** oder **`.forgejo/workflows/statichub.yml`**. Ein Actions-Secret im Repository hinterlegen. Der Runner braucht Python 3.11+, Git und eine zu `checkout` passende Node-Laufzeit. Das Label und die Quelle für Actions hängen von der Installation ab. Siehe [Gitea Actions](https://docs.gitea.com/usage/actions/overview/) und [Forgejo Actions](https://forgejo.org/docs/latest/user/actions/actions/).

```yaml
name: StaticHub
on:
  push:
    branches: [main]
jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: https://github.com/actions/checkout@v4
        with:
          persist-credentials: false
      - run: python3 ci/statichub.py dist
        env:
          STATICHUB_TOKEN: ${{ secrets.STATICHUB_TOKEN }}
          DEPLOY_COMMIT: ${{ github.sha }}
          DEPLOY_RUN: ${{ github.repository }}-${{ github.run_id }}
```

### Woodpecker CI

**`.woodpecker/statichub.yaml`**. Das Repository-Secret `statichub_token` für Push-Ereignisse anlegen und den [Workflow](https://woodpecker-ci.org/docs/usage/intro) auf `main` begrenzen.

```yaml
when:
  - event: push
    branch: main
steps:
  - name: deploy
    image: python:3.13-slim
    environment:
      STATICHUB_TOKEN:
        from_secret: statichub_token
    commands:
      - export DEPLOY_COMMIT="$CI_COMMIT_SHA" DEPLOY_RUN="$CI_PIPELINE_URL"
      - python3 ci/statichub.py dist
```

### Drone CI

**`.drone.yml`**. Im Repository das Secret `statichub_token` anlegen und die Freigabe für Pull Requests deaktiviert lassen. Der [Trigger](https://docs.drone.io/pipeline/docker/syntax/trigger/) erwartet einen Push auf `main`.

```yaml
kind: pipeline
type: docker
name: statichub
trigger:
  event: [push]
  branch: [main]
steps:
  - name: deploy
    image: python:3.13-slim
    environment:
      STATICHUB_TOKEN:
        from_secret: statichub_token
    commands:
      - export DEPLOY_COMMIT="$DRONE_COMMIT_SHA" DEPLOY_RUN="$DRONE_BUILD_LINK"
      - python3 ci/statichub.py dist
```

### TeamCity

In einer eigenen Build-Konfiguration den Branch-Filter auf den Hauptbranch setzen. Als [Build-Parameter](https://www.jetbrains.com/help/teamcity/configuring-build-parameters.html) `env.STATICHUB_TOKEN` vom Typ *Password* anlegen. Nach dem Checkout oder Artefakt-Download im Schritt *Command Line → Custom script* auf einem Linux-Agenten ausführen. Das Beispiel nimmt eine VCS-Wurzel und `main` als Standardbranch an.

```sh
set -eu
[ "%teamcity.build.branch.is_default%" = "true" ] || exit 1
export DEPLOY_COMMIT="%build.vcs.number%" DEPLOY_RUN="teamcity-%teamcity.build.id%"
python3 ci/statichub.py dist
```

### Bamboo

Für den Hauptbranch einen eigenen Deployment-Job mit Checkout und einer geschützten Passwortvariable `statichub_password` einrichten. Im *Script Task* die Variable über das Feld *Environment variables* als `STATICHUB_TOKEN=${bamboo.statichub_password}` zuordnen. In das Feld *Inline script* kommt folgender Block.

```sh
set -eu
[ "$bamboo_planRepository_branchName" = main ] || exit 1
export DEPLOY_COMMIT="$bamboo_planRepository_revision" DEPLOY_RUN="$bamboo_buildResultKey"
python3 ci/statichub.py dist
```

### AWS CodeBuild

**`buildspec.yml`** für ein eigenes CodeBuild-Projekt mit GitHub-Webhook. Im Webhook nach Push auf `^refs/heads/main$` filtern. Das Secret `statichub/production` als reinen Token-Text in [Secrets Manager](https://docs.aws.amazon.com/codebuild/latest/userguide/build-spec-ref.html) ablegen. Die Projektrolle benötigt Lesezugriff auf dieses Secret. Ein Linux-Standardimage mit Python 3.12 verwenden.

```yaml
version: 0.2
env:
  secrets-manager:
    STATICHUB_TOKEN: statichub/production
phases:
  install:
    runtime-versions:
      python: 3.12
  build:
    commands:
      - |
        set -eu
        test "$CODEBUILD_WEBHOOK_EVENT" = PUSH
        test "$CODEBUILD_WEBHOOK_HEAD_REF" = refs/heads/main
        export DEPLOY_COMMIT="$CODEBUILD_RESOLVED_SOURCE_VERSION" DEPLOY_RUN="$CODEBUILD_BUILD_ID"
        python3 ci/statichub.py dist
```

### Google Cloud Build

**`cloudbuild.yaml`**. Einen Push-Trigger mit Branch-Muster `^main$` einrichten. Das Build-Dienstkonto benötigt die Rolle *Secret Manager Secret Accessor* auf dem [Secret](https://docs.cloud.google.com/build/docs/securing-builds/use-secrets) `statichub-production`. Der Trigger liefert die Variablen für Branch und Commit.

```yaml
steps:
  - name: python:3.13-slim
    entrypoint: sh
    args:
      - -ec
      - |
        test "$$REF_NAME" = main
        python3 ci/statichub.py dist
    env:
      - 'REF_NAME=$BRANCH_NAME'
      - 'DEPLOY_COMMIT=$COMMIT_SHA'
      - 'DEPLOY_RUN=$BUILD_ID'
    secretEnv: [STATICHUB_TOKEN]
availableSecrets:
  secretManager:
    - versionName: projects/$PROJECT_ID/secrets/statichub-production/versions/latest
      env: STATICHUB_TOKEN
```

### Codemagic

**`codemagic.yaml`**. Eine Variablengruppe `statichub_production` mit dem als geheim markierten Token für diese App anlegen. Der [Workflow](https://docs.codemagic.io/codemagic-yaml-cheatsheet.html) kann beispielsweise die statische Webversion einer App veröffentlichen.

```yaml
workflows:
  statichub:
    name: StaticHub
    environment:
      groups:
        - statichub_production
    triggering:
      events: [push]
      branch_patterns:
        - pattern: main
          include: true
          source: true
    scripts:
      - name: Website hochladen
        script: |
          export DEPLOY_COMMIT="$CM_COMMIT" DEPLOY_RUN="$CM_BUILD_ID"
          python3 ci/statichub.py dist
```

### Bitrise

In **`bitrise.yml`** ergänzen. Bei vorhandenem `workflows` nur den Eintrag `statichub` einfügen. Das Token als App-Secret ohne Zugriff für Pull Requests speichern. Den Workflow im Trigger-Editor nur mit Pushes auf `main` verbinden. Bei vorhandenem Checkout genügt der zweite Schritt.

```yaml
workflows:
  statichub:
    steps:
      - git-clone@8: {}
      - script@1:
          title: StaticHub
          inputs:
            - content: |
                #!/bin/bash
                set -eu
                test "$BITRISE_GIT_BRANCH" = main
                test -z "${BITRISE_PULL_REQUEST:-}"
                export DEPLOY_COMMIT="$GIT_CLONE_COMMIT_HASH" DEPLOY_RUN="$BITRISE_BUILD_URL"
                python3 ci/statichub.py dist
```

### Semaphore

Diesen Block in **`.semaphore/semaphore.yml`** einfügen. Bei vorhandenem `blocks` nur den Listeneintrag übernehmen. Für den [Pipeline-Block](https://docs.semaphore.io/reference/pipeline-yaml) ein Secret `statichub-production` mit der Variablen `STATICHUB_TOKEN` bereitstellen. Einen Agenten mit Python 3.11+ auswählen.

```yaml
blocks:
  - name: StaticHub
    run:
      when: "branch = 'main'"
    task:
      secrets:
        - name: statichub-production
      jobs:
        - name: Website hochladen
          commands:
            - checkout
            - export DEPLOY_COMMIT="$SEMAPHORE_GIT_SHA" DEPLOY_RUN="$SEMAPHORE_WORKFLOW_ID"
            - python3 ci/statichub.py dist
```

## Andere Runner und lokale Tests

Hier liefert der Runner `STATICHUB_TOKEN` bereits als Umgebungsvariable. Lege die Branch-Regel in der CI fest. Für einen lokalen Versuch zuerst eine Testdomain im Freigabemodus wählen. Die Befehle senden die Website tatsächlich an StaticHub.

### Linux und macOS

```sh
set -eu
export DEPLOY_COMMIT="$(git rev-parse HEAD)"
python3 ci/statichub.py dist
```

### Windows

PowerShell mit Python Launcher und Git. Bei einer Pipeline muss der Rückgabewert des Skripts an den Runner weitergereicht werden.

```powershell
$env:DEPLOY_COMMIT = git rev-parse HEAD
if ($LASTEXITCODE -ne 0) { throw "Git-Revision fehlt" }
py -3 ci/statichub.py dist
if ($LASTEXITCODE -ne 0) { throw "StaticHub-Deployment fehlgeschlagen" }
```

## Ergebnis prüfen

| Jobausgabe | Nächster Schritt |
|---|---|
| `Revision 42 – live` | Die öffentliche Website öffnen und die Änderung prüfen. |
| `Revision 42 – draft_or_superseded` | Im Portal die Revisionsnummer vergleichen. Im [Freigabemodus](freigabe.md) den aktuellen Draft prüfen und freigeben. Eine ältere Revision kann bereits ersetzt worden sein. |
| HTTP 401 | Secret-Zuordnung, Branch-Schutz und Token der gewählten Domain prüfen. |
| HTTP 409 | Dieselbe Laufkennung wurde mit anderen Archivdaten verwendet. Für einen neuen Build eine neue Pipeline starten. |
| HTTP 413 oder 507 | Archivgröße, freien Speicher und Warteschlange prüfen. |
| `failed` oder Fehlercode | Im Portal die Revision und auf dem Server den Deployment-Worker prüfen. [Archivregeln und Fehlercodes](deployment.md#antworten) beachten. |
| Zeitüberschreitung | Der Auftrag kann weiterlaufen. Vor einem erneuten Upload die im Job ausgegebene Statusadresse mit demselben Token abfragen. |

Für die letzte Prüfung die UUID aus der Jobausgabe übernehmen. Die Statusadresse bleibt auf demselben API-Host. In einer Shell mit gesetztem `STATICHUB_TOKEN` und deaktivierter Befehlsausgabe ausführen.

```sh
set +x
job_id=00000000-0000-0000-0000-000000000000
curl --fail-with-body --silent --show-error --max-time 20 \
  -H "Authorization: Bearer $STATICHUB_TOKEN" \
  "https://api.example.com/api/v1/deployments/$job_id/"
```
