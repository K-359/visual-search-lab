#!/bin/bash
# コンテナの通信を絞る iptables のルール（ADR 0015、security.md「コンテナが侵害されたときの影響」）。
#   1. IMDS（169.254.169.254）には、api・thumbnailer だけが届く（IAM ロールを使うのはこの2つだけ）
#   2. api・thumbnailer 以外のコンテナは、外（インターネット・tailnet・VPC）への新しい通信を始められない。
#      PostgreSQL・Qdrant・web・query-embedder は外に出る必要がないので、侵害されてもデータを外へ送れないようにする
# ホスト自身の通信（OUTPUT）は対象外。コンテナの通信（FORWARD）だけを、Docker が残す DOCKER-USER チェーンで絞る。
# Docker より先に実行し（vsl-imds-guard.service）、コンテナが起動する前から絞っておく。
# IP は compose.aws.yaml で決めている（api・thumbnailer は固定、ほかは 172.30.0.128/25 から自動で割り当て）。
set -euo pipefail

ALLOWED=(172.30.0.10 172.30.0.11) # api, thumbnailer
IMDS=169.254.169.254/32
COMPOSE_NET=172.30.0.0/24
DYNAMIC=172.30.0.128/25 # api・thumbnailer 以外のコンテナ

iptables -N DOCKER-USER 2>/dev/null || true
iptables -N VSL-IMDS 2>/dev/null || iptables -F VSL-IMDS
for ip in "${ALLOWED[@]}"; do
  iptables -A VSL-IMDS -s "$ip/32" -j RETURN
done
iptables -A VSL-IMDS -j DROP

iptables -C DOCKER-USER -d "$IMDS" -j VSL-IMDS 2>/dev/null || iptables -I DOCKER-USER -d "$IMDS" -j VSL-IMDS

# 2. api・thumbnailer 以外のコンテナの、外への新しい通信を止める。
#    Compose のネットワークの中の通信と、公開しているポート（Web 画面・PostgreSQL・Qdrant）への応答は通す。
#    Docker は DOCKER-USER の最後に RETURN を置くので、-A ではなく -I で先頭に入れる
iptables -N VSL-EGRESS 2>/dev/null || iptables -F VSL-EGRESS
iptables -A VSL-EGRESS -d "$COMPOSE_NET" -j RETURN
iptables -A VSL-EGRESS -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
iptables -A VSL-EGRESS -j DROP
iptables -C DOCKER-USER -s "$DYNAMIC" -j VSL-EGRESS 2>/dev/null || iptables -I DOCKER-USER -s "$DYNAMIC" -j VSL-EGRESS
# Docker が起動する前でも DOCKER-USER を通るようにする（Docker は起動時に同じジャンプを入れる）
iptables -C FORWARD -j DOCKER-USER 2>/dev/null || iptables -I FORWARD -j DOCKER-USER

iptables -S VSL-IMDS
iptables -S VSL-EGRESS
