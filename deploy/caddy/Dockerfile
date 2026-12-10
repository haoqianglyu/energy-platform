# Caddy 镜像：构建阶段在容器里 npm ci && npm run build（服务器不用装 Node），产物 web/dist 拷进 /srv/dist
FROM node:24.22.2-alpine3.23 AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
ARG NPM_REGISTRY=https://registry.npmjs.org/
RUN npm ci --no-audit --no-fund --registry "$NPM_REGISTRY"
COPY web/ ./
# npm run build 最后跑 web/scripts/check-dist.mjs：要对照仓库根 tests/fixtures（相对 /web 是 ../tests/fixtures）查产物里有没有测试夹具；
# 只拷进构建阶段，最终镜像只拿 /web/dist
COPY tests/fixtures /tests/fixtures
RUN npm run build

FROM caddy:2.11.9-alpine
COPY deploy/caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=web /web/dist /srv/dist
