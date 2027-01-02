# CI/CD mit StaticHub

Am Ende einer erfolgreichen Pipeline lädt die CI die **fertige Website** an `https://api.example.com/api/v1/deployments/` hoch. Welches Projekt das Archiv erhält, bestimmt ausschließlich das Deploy-Token. Im Freigabemodus entsteht ein Draft, im Direktmodus kann die Website sofort live gehen.

## Welcher Upload passt zu meiner Pipeline?

Für ein fertiges ZIP- oder tar.gz-Archiv genügt **ein curl-Aufruf**. Wenn ein grüner CI-Job auch die erfolgreiche Verarbeitung bestätigen soll, verwende den Deploy-Client oder frage den Status selbst ab. Bei HTTP 202 kann der Worker das Archiv später noch ablehnen. Auch eine passende SHA-256-Prüfsumme ändert daran nichts.

| Variante | Vorteil | Nachteil |
|---|---|---|
| [Minimaler Upload mit curl](deployment.md#minimaler-upload-mit-curl) | Funktioniert ohne Docker und mit vorhandenen Archiven. Commit und Prüfsumme lassen sich einzeln ergänzen. | Du musst den Status selbst prüfen. Der einfache Token-Header kann in der Prozessliste sichtbar sein. |
| [Deploy-Image](#variante-a-fertiges-deploy-image) | Ein Aufruf verpackt den Ordner, lädt ihn hoch und wartet auf das Ergebnis. Alle Werkzeuge sind enthalten. | Der Runner muss Container ausführen und das Image beziehen können. |
| [Shell-Skript](#variante-b-busybox-shell-auf-alpine) | Derselbe Client mit denselben Prüfungen läuft auch ohne Docker. | Du installierst die Werkzeuge und hältst die Skriptkopie selbst aktuell. |

Beide Client-Varianten prüfen den Webroot vorab, erzeugen ein reproduzierbares Archiv und übergeben das Token über die Standardeingabe an curl. Bei einem Fehler oder Timeout bricht der Client mit einem Fehlercode ab. Im Freigabemodus bedeutet Erfolg, dass die Revision verarbeitet wurde. Die Freigabe erfolgt separat im Portal.

**Schnelleinstieg** · [curl](deployment.md#minimaler-upload-mit-curl) · [Deploy-Image](#variante-a-fertiges-deploy-image) · [BusyBox-Shell](#variante-b-busybox-shell-auf-alpine) · [Einstellungen](#gemeinsame-einstellungen)

| Ausgangspunkt | Passendes Beispiel |
|---|---|
| Neue Pipeline mit Build und Übergabe des Artefakts | [GitHub Actions](#github-actions), [GitLab CI/CD](#gitlab-cicd) |
| Fertiger Webroot oder vorhandene Pipeline | [Bitbucket](#bitbucket-pipelines), [Azure](#azure-pipelines), [CircleCI](#circleci), [Jenkins](#jenkins), [Buildkite](#buildkite), [Travis CI](#travis-ci) |
| Eigene CI-Infrastruktur | [Gitea und Forgejo](#gitea-und-forgejo-actions), [Woodpecker](#woodpecker-ci), [Drone](#drone-ci), [TeamCity](#teamcity), [Bamboo](#bamboo) |
| Cloud-Builds | [AWS CodeBuild](#aws-codebuild), [Google Cloud Build](#google-cloud-build) |
| Weitere Build-Dienste | [Codemagic](#codemagic), [Bitrise](#bitrise), [Semaphore](#semaphore) |
| Andere Systeme | [Linux und macOS](#linux-und-macos), [Windows](#windows) |

## Einmal pro Repository

1. Im [Portal](portal.md#deploy-tokens) für die Zieldomain ein Deploy-Token erzeugen lassen. Den einmalig angezeigten Wert als geschütztes Secret `STATICHUB_TOKEN` bei der CI hinterlegen. Für jede Domain ein eigenes Token verwenden.
2. Als `STATICHUB_URL` den HTTPS-Host der Upload-API eintragen. Ersetze in den Beispielen `https://api.example.com` durch deinen Host ohne Pfad. Die Zielwebsite ergibt sich aus dem Token.
3. Den fertigen Webroot bereitstellen. Ein Hugo-Projekt kann auch [StaticHub bauen](hugo.md), dann lädst du das Projekt hoch. Die Beispiele verwenden `main` und `dist/`. Passe beides bei Bedarf an. Der Inhalt von `dist/` einschließlich `.well-known/` landet direkt im Archiv. Nimm einen separaten Ordner ohne Zugangsdaten, Links oder Spezialdateien.

!!! warning "Zugangsdaten schützen"
    Begrenze das Secret beim Anbieter auf vertrauenswürdige Deployments vom geschützten Hauptbranch. Verweigere Zugriff für Pull Requests, Forks und fremde Builds. Ein Branch-Filter in der YAML-Datei allein schützt kein Secret vor geändertem Pipeline-Code. Gib das Token möglichst nur dem Upload-Schritt.

## Mit einem KI-Harness einrichten

Der [StaticHub-Skill](https://github.com/swarnat/statichub2/tree/main/skills/statichub) besteht aus einer kurzen `SKILL.md` und einzelnen Anleitungen in `references/`. Für die normale Veröffentlichung liest der Harness nur die Anleitung zum Deployment. Datenquellen, ChurchTools, Formulare und Uploadordner lädt er bei Bedarf. Installiere den Ordner einmal, damit das auch ohne Netz funktioniert.

```bash
ziel="$HOME/.claude/skills/statichub"
mkdir -p "$ziel/references"
for datei in SKILL.md references/{deployment,data-sources,churchtools,forms,editor}.md; do
  curl -fsSL "https://raw.githubusercontent.com/swarnat/statichub2/main/skills/statichub/$datei" \
    -o "$ziel/$datei" || exit 1
done
```

Öffne danach das Website-Repository im Harness und schreibe zum Beispiel „Veröffentliche diese Website mit StaticHub unter `www.example.org`“. Der Harness bereitet den CI-Job vor und nennt die Schritte im Portal. Domain, Token und Rechte legt weiterhin ein Plattform-Admin an. Trage das Token selbst in der CI ein und gib es nie in den Chat. Wiederhole den Download, um den Skill zu aktualisieren. Andere Harnesse können denselben Ordner verwenden. Bei einer Einzelinstallation der `SKILL.md` benötigt der Harness für die ausgewählte Anleitung Zugriff auf GitHub.

## Variante A – Fertiges Deploy-Image

Das separate Alpine-Image **`swarnat/statichub:deploy-1`** enthält den Befehl `statichub-deploy` und alle Werkzeuge. Für diesen Weg brauchst du keine Skriptdatei in deinem Projekt. Ein Docker-Runner kann den folgenden Befehl direkt nach dem Build ausführen. Die Umgebungsvariable `STATICHUB_TOKEN` muss bereits gesetzt sein.

```sh
docker run --rm -e STATICHUB_TOKEN -e STATICHUB_URL=https://api.example.com \
  -v "$PWD/dist:/work/dist:ro" swarnat/statichub:deploy-1
```

Der Container startet mit `statichub-deploy` im Verzeichnis `/work`. Als CI-Job-Image lässt er sich mit den normalen Shell-Befehlen des Runners nutzen. Es läuft kein Server. Das Image wird nach Änderungen am Client auf `main` für Linux/amd64 geprüft und auf Docker Hub veröffentlicht. Für einen festen Stand wähle den Tag `deploy-1-<vollständige Git-SHA des Client-Builds>`. Der Server verwendet weiterhin sein eigenes Image.

## Variante B – BusyBox Shell auf Alpine

Kopiere den folgenden Block mit Unix-Zeilenenden einmal als **`ci/statichub-deploy`** ins Website-Repository. Alternativ die [Skriptdatei im StaticHub-Repository](https://github.com/swarnat/statichub2/blob/main/deploy/client/statichub-deploy) aus einem geprüften Commit übernehmen. Die Dokumentation bindet genau die Datei aus dem Image-Build ein.

```sh
--8<-- "statichub-deploy"
```

In einem normalen Alpine-Job mit dem ausgecheckten Skript und dem Build-Artefakt reichen diese zwei Befehle. Die Shell und die Standardwerkzeuge liefert BusyBox. Die zusätzlichen Pakete übernehmen HTTPS, JSON und die reproduzierbare Archivierung.

```sh
apk add --no-cache ca-certificates curl jq tar
STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
```

Wenn du keine weitere Datei einchecken möchtest, kannst du den Skriptinhalt auch direkt als mehrzeiligen Shell-Schritt in einen eigenen Job kopieren. Setze vorher `STATICHUB_URL`, `STATICHUB_OUTPUT_DIR` und das Secret. Der Schritt muss ohne Positionsargumente in einer eigenen Shell laufen.

## Gemeinsame Einstellungen

Diese Variablen gelten für das Deploy-Image und das Shell-Skript. Beim direkten curl-Aufruf wählst du die [HTTP-Header](deployment.md#optionale-header) selbst.

| Variable | Verwendung |
|---|---|
| `STATICHUB_URL` | Pflicht, zum Beispiel `https://api.example.com`. |
| `STATICHUB_TOKEN` | Pflicht, Secret der Zieldomain. |
| `STATICHUB_OUTPUT_DIR` | Standard `dist`. Ein Pfad als erstes Argument hat Vorrang. |
| `DEPLOY_COMMIT` | Commit-Hash für die Revisionshistorie. Übermittle für die Zuordnung im KI-Editor die vollständige Commit-ID des Zielbranches nach dem Merge. |
| `DEPLOY_RUN` | Eindeutige, öffentliche Laufkennung pro Ziel, etwa eine Pipeline-URL. Fehlt sie, erzeugt der Client eine zufällige Kennung. |

Beide Varianten benötigen im temporären Verzeichnis Platz für das komprimierte Archiv. Beide senden ein `tar.gz` mit SHA-256-Prüfsumme. Die Kennung bestimmt den Idempotenzschlüssel. Bei einem wiederholten Upload mit gleicher Kennung erwartet StaticHub ein bytegleiches Archiv. Verwende dafür denselben Client und dasselbe Build-Artefakt. Für einen neuen Build wähle eine neue Kennung.

HTTP 202 bestätigt nur die Annahme. Der Client fragt den Status ausschließlich beim eingestellten Host ab und folgt keinen Weiterleitungen. Er wartet bis zu zehn Minuten zuzüglich der letzten Anfrage. Bei synchroner Verarbeitung wertet er die Antwort direkt aus.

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

## GitLab CI/CD

Datei **`.gitlab-ci.yml`**. Eine [kopierbare Konfiguration](https://github.com/swarnat/statichub2/blob/main/examples/gitlab-ci.yml) liegt im Repository. Unter *Settings → CI/CD → Variables* eine maskierte, geschützte [Variable](https://docs.gitlab.com/ci/variables/) mit Umgebung `production` hinterlegen und den Standardbranch schützen. Der Deploy-Job übernimmt nur das [Artefakt des Build-Jobs](https://docs.gitlab.com/ci/yaml/needs/). Bei einer bestehenden Pipeline die Stages zusammenführen.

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
  image: swarnat/statichub:deploy-1
  variables:
    STATICHUB_URL: https://api.example.com
  needs: [build]
  environment: production
  resource_group: statichub-production
  rules:
    - if: '$CI_PIPELINE_SOURCE == "push" && $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH'
  script:
    - export DEPLOY_COMMIT="$CI_COMMIT_SHA" DEPLOY_RUN="$CI_PIPELINE_URL"
    - statichub-deploy
```

**Alternative mit BusyBox.** Für denselben Build-Job kannst du den gesamten Deploy-Job durch diesen Block ersetzen. Lege dafür das Skript aus Variante B im Repository ab.

```yaml
deploy:
  stage: deploy
  image: alpine:3.23
  needs: [build]
  environment: production
  resource_group: statichub-production
  rules:
    - if: '$CI_PIPELINE_SOURCE == "push" && $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH'
  before_script:
    - apk add --no-cache ca-certificates curl jq tar
  script:
    - export DEPLOY_COMMIT="$CI_COMMIT_SHA" DEPLOY_RUN="$CI_PIPELINE_URL"
    - STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
```

## Weitere Plattformen

Die folgenden Beispiele starten mit einer fertigen Website in `dist/`. Für einen ersten Test kannst du `dist/index.html` mit einem kurzen Text einchecken. Bei einem separaten Build muss dessen Artefakt vor dem Aufruf im Deployment-Job bereitliegen. Ein neuer Runner übernimmt das Arbeitsverzeichnis des vorherigen Jobs üblicherweise nicht. Bei `sh ci/statichub-deploy` gelten die Voraussetzungen aus Variante B. Linux-Agenten brauchen curl, jq, GNU tar, gzip und die üblichen Shell-Werkzeuge einschließlich `sort -z`. Bei `statichub-deploy` kommt der Client direkt aus dem Image.

### Bitbucket Pipelines

**`bitbucket-pipelines.yml`**. In der Deployment-Umgebung `production` eine [gesicherte Variable](https://support.atlassian.com/bitbucket-cloud/docs/variables-and-secrets/) anlegen. Bei Bedarf den Namen der Umgebung anpassen.

```yaml
image: swarnat/statichub:deploy-1
pipelines:
  branches:
    main:
      - step:
          name: StaticHub
          deployment: production
          script:
            - export DEPLOY_COMMIT="$BITBUCKET_COMMIT"
            - export DEPLOY_RUN="$BITBUCKET_REPO_FULL_NAME-$BITBUCKET_BUILD_NUMBER"
            - STATICHUB_URL=https://api.example.com statichub-deploy dist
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
  - script: STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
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
      - image: cimg/base:stable
    steps:
      - checkout
      - run: |
          export DEPLOY_COMMIT="$CIRCLE_SHA1" DEPLOY_RUN="$CIRCLE_WORKFLOW_ID"
          STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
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

**`Jenkinsfile`** für eine Multibranch-Pipeline mit Linux-Agent und den Werkzeugen aus Variante B. Ein [Secret Text Credential](https://www.jenkins.io/doc/book/pipeline/jenkinsfile/#handling-credentials) mit der ID `statichub-production` im geschützten Deployment-Ordner anlegen. Jenkins checkt das Repository standardmäßig aus.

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
                        STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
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
      STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
```

### Travis CI

**`.travis.yml`**. Das Token in den [Repository-Einstellungen](https://docs.travis-ci.com/user/environment-variables/) ohne Ausgabe im Log speichern. Dieses eigenständige Beispiel auf ein vertrauenswürdiges Deployment-Repository beschränken.

```yaml
language: shell
if: branch = main AND type = push
install: skip
script:
  - export DEPLOY_COMMIT="$TRAVIS_COMMIT" DEPLOY_RUN="$TRAVIS_REPO_SLUG-$TRAVIS_BUILD_ID"
  - STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
```

### Gitea und Forgejo Actions

**`.gitea/workflows/statichub.yml`** oder **`.forgejo/workflows/statichub.yml`**. Ein Actions-Secret im Repository hinterlegen. Der Runner braucht die Werkzeuge aus Variante B, Git und eine zu `checkout` passende Node-Laufzeit. Das Label und die Quelle für Actions hängen von der Installation ab. Siehe [Gitea Actions](https://docs.gitea.com/usage/actions/overview/) und [Forgejo Actions](https://forgejo.org/docs/latest/user/actions/actions/).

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
      - run: STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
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
    image: swarnat/statichub:deploy-1
    environment:
      STATICHUB_TOKEN:
        from_secret: statichub_token
    commands:
      - export DEPLOY_COMMIT="$CI_COMMIT_SHA" DEPLOY_RUN="$CI_PIPELINE_URL"
      - STATICHUB_URL=https://api.example.com statichub-deploy dist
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
    image: swarnat/statichub:deploy-1
    environment:
      STATICHUB_TOKEN:
        from_secret: statichub_token
    commands:
      - export DEPLOY_COMMIT="$DRONE_COMMIT_SHA" DEPLOY_RUN="$DRONE_BUILD_LINK"
      - STATICHUB_URL=https://api.example.com statichub-deploy dist
```

### TeamCity

In einer eigenen Build-Konfiguration den Branch-Filter auf den Hauptbranch setzen. Als [Build-Parameter](https://www.jetbrains.com/help/teamcity/configuring-build-parameters.html) `env.STATICHUB_TOKEN` vom Typ *Password* anlegen. Nach dem Checkout oder Artefakt-Download im Schritt *Command Line → Custom script* auf einem Linux-Agenten ausführen. Das Beispiel nimmt eine VCS-Wurzel und `main` als Standardbranch an.

```sh
set -eu
[ "%teamcity.build.branch.is_default%" = "true" ] || exit 1
export DEPLOY_COMMIT="%build.vcs.number%" DEPLOY_RUN="teamcity-%teamcity.build.id%"
STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
```

### Bamboo

Für den Hauptbranch einen eigenen Deployment-Job mit Checkout und einer geschützten Passwortvariable `statichub_password` einrichten. Im *Script Task* die Variable über das Feld *Environment variables* als `STATICHUB_TOKEN=${bamboo.statichub_password}` zuordnen. In das Feld *Inline script* kommt folgender Block.

```sh
set -eu
[ "$bamboo_planRepository_branchName" = main ] || exit 1
export DEPLOY_COMMIT="$bamboo_planRepository_revision" DEPLOY_RUN="$bamboo_buildResultKey"
STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
```

### AWS CodeBuild

**`buildspec.yml`** für ein eigenes CodeBuild-Projekt mit GitHub-Webhook. Im Webhook nach Push auf `^refs/heads/main$` filtern. Das Secret `statichub/production` als reinen Token-Text in [Secrets Manager](https://docs.aws.amazon.com/codebuild/latest/userguide/build-spec-ref.html) ablegen. Die Projektrolle benötigt Lesezugriff auf dieses Secret. Ein Linux-Standardimage mit den Werkzeugen aus Variante B verwenden.

```yaml
version: 0.2
env:
  secrets-manager:
    STATICHUB_TOKEN: statichub/production
phases:
  build:
    commands:
      - |
        set -eu
        test "$CODEBUILD_WEBHOOK_EVENT" = PUSH
        test "$CODEBUILD_WEBHOOK_HEAD_REF" = refs/heads/main
        export DEPLOY_COMMIT="$CODEBUILD_RESOLVED_SOURCE_VERSION" DEPLOY_RUN="$CODEBUILD_BUILD_ID"
        STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
```

### Google Cloud Build

**`cloudbuild.yaml`**. Einen Push-Trigger mit Branch-Muster `^main$` einrichten. Das Build-Dienstkonto benötigt die Rolle *Secret Manager Secret Accessor* auf dem [Secret](https://docs.cloud.google.com/build/docs/securing-builds/use-secrets) `statichub-production`. Der Trigger liefert die Variablen für Branch und Commit.

```yaml
steps:
  - name: swarnat/statichub:deploy-1
    entrypoint: sh
    args:
      - -ec
      - |
        test "$$REF_NAME" = main
        STATICHUB_URL=https://api.example.com statichub-deploy dist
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
          STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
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
                #!/bin/sh
                set -eu
                test "$BITRISE_GIT_BRANCH" = main
                test -z "${BITRISE_PULL_REQUEST:-}"
                export DEPLOY_COMMIT="$GIT_CLONE_COMMIT_HASH" DEPLOY_RUN="$BITRISE_BUILD_URL"
                STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
```

### Semaphore

Diesen Block in **`.semaphore/semaphore.yml`** einfügen. Bei vorhandenem `blocks` nur den Listeneintrag übernehmen. Für den [Pipeline-Block](https://docs.semaphore.io/reference/pipeline-yaml) ein Secret `statichub-production` mit der Variablen `STATICHUB_TOKEN` bereitstellen. Einen Agenten mit den Werkzeugen aus Variante B auswählen.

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
            - STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
```

## Andere Runner und lokale Tests

Hier liefert der Runner `STATICHUB_TOKEN` bereits als Umgebungsvariable. Lege die Branch-Regel in der CI fest. Für einen lokalen Versuch zuerst eine Testdomain im Freigabemodus wählen. Die Befehle senden die Website tatsächlich an StaticHub.

### Linux und macOS

Unter macOS mit Docker Desktop nimm den Docker-Aufruf aus Variante A. Auf einem Linux-Runner mit den Werkzeugen aus Variante B kannst du das Skript direkt aufrufen.

```sh
set -eu
export DEPLOY_COMMIT="$(git rev-parse HEAD)"
STATICHUB_URL=https://api.example.com sh ci/statichub-deploy dist
```

### Windows

PowerShell mit Git und Docker Desktop im Linux-Container-Modus. Bei einer Pipeline muss der Rückgabewert des Skripts an den Runner weitergereicht werden.

```powershell
$env:DEPLOY_COMMIT = git rev-parse HEAD
if ($LASTEXITCODE -ne 0) { throw "Git-Revision fehlt" }
docker run --rm -e STATICHUB_TOKEN -e DEPLOY_COMMIT -e STATICHUB_URL=https://api.example.com `
  -v "${PWD}/dist:/work/dist:ro" swarnat/statichub:deploy-1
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
printf 'Authorization: Bearer %s\n' "$STATICHUB_TOKEN" |
  curl -q --fail-with-body --silent --show-error --max-time 20 --header @- \
    "https://api.example.com/api/v1/deployments/$job_id/"
```
