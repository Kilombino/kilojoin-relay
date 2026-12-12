# Kilojoin Relay: strfry (pinned by digest) + Python for its write policy, the supervisor and
# the app's page. One image, three roles: the relay (supervisor.py, the default) and the page
# (panel.py); Tor runs from its own image.
FROM ghcr.io/hoytech/strfry@sha256:4773acf70ba58196ba9f5b3dcf73de59aaa500e1ce6460c97ed7d788683a72e4
USER root
RUN apk add --no-cache python3 py3-lmdb \
    && rm -rf /var/cache/apk/* \
    && mkdir -p /run/kj /settings \
    && chown strfry:strfry /run/kj /settings /app/strfry-db \
    && chmod 700 /run/kj
COPY kjrelay/ /opt/kjrelay/
RUN chmod 755 /opt/kjrelay/policy.py /opt/kjrelay/supervisor.py /opt/kjrelay/panel.py \
    && python3 -m py_compile /opt/kjrelay/*.py && find /opt/kjrelay -name '__pycache__' -prune -exec rm -rf {} +
ARG VERSION=dev
ENV KJRELAY_VERSION=$VERSION \
    KJRELAY_SETTINGS=/settings/relay.env \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
LABEL org.opencontainers.image.title="Kilojoin Relay" \
      org.opencontainers.image.description="A Nostr relay only for Kilojoin (kinds 2023 and 32022), reached over Tor" \
      org.opencontainers.image.source="https://github.com/Kilombino/kilojoin-relay" \
      org.opencontainers.image.licenses="GPL-3.0-only"
USER strfry
WORKDIR /app
ENTRYPOINT ["python3", "/opt/kjrelay/supervisor.py"]
