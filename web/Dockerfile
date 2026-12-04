# ベースイメージはダイジェストで固定する（security.md）
FROM node:24-alpine@sha256:da569d43a16b0fb87cfd57abdbf55e8bf7175a19683ebca4328bbddb68061a4c AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.29-alpine@sha256:0c79d56aee561a1d81c63f00eee5fb5fe29279560cdc55e91425133104c7fbe6
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
