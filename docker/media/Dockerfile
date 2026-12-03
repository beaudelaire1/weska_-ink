# Read-only file server for uploaded media (product and collection images).
FROM caddy:2.10-alpine
COPY docker/media/Caddyfile /etc/caddy/Caddyfile
# The media volume is shared with the web container (uid 10001), which writes uploads. If this
# service happens to create the volume, Docker copies /srv's ownership into it (only when /srv
# has content, hence .keep): keep it 10001.
RUN mkdir -p /srv && touch /srv/.keep && chown -R 10001:10001 /srv
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
