# ベースイメージはダイジェストで固定する（security.md）
FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# 公式の nginx イメージを使う。非特権版（nginxinc/nginx-unprivileged）は更新が遅れていて、
# 2026-12-05 時点で修正前の 1.30.6 だった（ECR のスキャンで nginx の CRITICAL が見つかった）
FROM nginx:1.30.9-alpine@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce AS web
# ベースイメージの公開より後に出たセキュリティ更新を当て、root ではなく nginx ユーザー（101）で動くようにする。
# PID ファイルを /tmp に移し、キャッシュのディレクトリを nginx ユーザーのものにする
RUN apk upgrade --no-cache \
 && sed -i -e '/^user /d' -e 's,^pid .*;,pid /tmp/nginx.pid;,' /etc/nginx/nginx.conf \
 && chown -R nginx:nginx /var/cache/nginx
USER nginx
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
