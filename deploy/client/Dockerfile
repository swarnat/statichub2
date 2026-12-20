FROM alpine:3.23
RUN apk add --no-cache ca-certificates curl jq tar
COPY --chmod=755 statichub-deploy /usr/local/bin/statichub-deploy
WORKDIR /work
CMD ["statichub-deploy"]
