# Hilfsbefehle für das Docker-Image. Es gibt nur den Tag "latest".
IMAGE ?= swarnat/statichub

.PHONY: help build push

help: ## Zeigt die verfügbaren Befehle
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/'

build: ## Baut das Image $(IMAGE):latest
	docker build -t $(IMAGE):latest .

push: build ## Baut das Image und lädt $(IMAGE):latest auf Docker Hub (vorher: docker login)
	docker push $(IMAGE):latest
