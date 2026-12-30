# ベースイメージはダイジェストで固定する（security.md）
FROM node:24-alpine@sha256:da569d43a16b0fb87cfd57abdbf55e8bf7175a19683ebca4328bbddb68061a4c AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# 公式の nginx イメージを使う。非特権版（nginxinc/nginx-unprivileged）は更新が遅れていて、
# 2026-12-05 時点で修正前の 1.30.6 だった（ECR のスキャンで nginx の CRITICAL が見つかった）
FROM nginx:1.30.8-alpine@sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3 AS web
# ベースイメージの公開より後に出たセキュリティ更新を当て、root ではなく nginx ユーザー（101）で動くようにする。
# PID ファイルを /tmp に移し、キャッシュのディレクトリを nginx ユーザーのものにする
RUN apk upgrade --no-cache \
 && sed -i -e '/^user /d' -e 's,^pid .*;,pid /tmp/nginx.pid;,' /etc/nginx/nginx.conf \
 && chown -R nginx:nginx /var/cache/nginx
USER nginx
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
