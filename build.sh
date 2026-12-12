#!/bin/sh
# Build ghcr.io/kilombino/kilojoin-relay:<version> for amd64 + arm64.
#   ./build.sh <version> [push]     (push needs `docker login ghcr.io`)
# SOURCE_DATE_EPOCH = the commit's time and rewrite-timestamp: same commit => same digest.
set -eu
V=${1:?version}
EPOCH=$(git log -1 --format=%ct)
OUT=type=oci,dest=kilojoin-relay-$V.tar,rewrite-timestamp=true
[ "${2:-}" = push ] && OUT=type=image,name=ghcr.io/kilombino/kilojoin-relay:$V,push=true,rewrite-timestamp=true
SOURCE_DATE_EPOCH=$EPOCH docker buildx build --builder "${BUILDER:-limited2}" \
    --platform linux/amd64,linux/arm64 --provenance=false --sbom=false \
    --build-arg SOURCE_DATE_EPOCH="$EPOCH" --build-arg VERSION="$V" \
    --label org.opencontainers.image.version="$V" \
    --label org.opencontainers.image.revision="$(git rev-parse HEAD)" \
    --output "$OUT" .
