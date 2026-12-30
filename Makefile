# Hilfsbefehle für die beiden Tags desselben Docker-Images.
IMAGE ?= swarnat/statichub

.PHONY: help build build-slim push

help: ## Zeigt die verfügbaren Befehle
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/'

build: ## Baut das Image $(IMAGE):latest
	docker build -t $(IMAGE):latest .

build-slim: ## Baut das Image $(IMAGE):slim
	docker build --target slim -t $(IMAGE):slim .

push: build ## Baut das Image und lädt $(IMAGE):latest auf Docker Hub (vorher: docker login)
	docker push $(IMAGE):latest

.PHONY: verify-renderer
verify-renderer: ## Prüft und baut den Linux-Renderer für die aktive Projektumgebung
	test "$$(GOTOOLCHAIN=local go env GOVERSION)" = "go$$(awk '/^go / {print $$2}' renderer/go.mod)"
	test -z "$$(gofmt -l renderer)"
	cd renderer && GOTOOLCHAIN=local go vet ./... && GOTOOLCHAIN=local go test -count=1 -coverprofile=../renderer.coverage ./...
	sed -i 's|^statichub/renderer/|renderer/|' renderer.coverage
	cd renderer && GOTOOLCHAIN=local go build -trimpath -buildvcs=false -o "$${UV_PROJECT_ENVIRONMENT:-../.venv}/bin/statichub-render" .
