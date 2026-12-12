FROM --platform=$BUILDPLATFORM caddy:2-builder AS build
ARG TARGETOS
ARG TARGETARCH
RUN GOOS=$TARGETOS GOARCH=$TARGETARCH xcaddy build --with github.com/mholt/caddy-ratelimit

FROM caddy:2
COPY --from=build /usr/bin/caddy /usr/bin/caddy
COPY deploy/Caddyfile.token /etc/caddy/Caddyfile.token
COPY deploy/Caddyfile.oauth /etc/caddy/Caddyfile.oauth
COPY deploy/docs /srv/docs
