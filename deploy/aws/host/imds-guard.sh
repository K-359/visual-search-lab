#!/bin/bash
# コンテナから IMDS（169.254.169.254）への通信を、api・thumbnailer 以外は遮断する（ADR 0015）。
# ホスト自身の通信（OUTPUT）は対象外。コンテナの通信（FORWARD）だけを、Docker が残す DOCKER-USER チェーンで絞る。
# Docker より先に実行し（vsl-imds-guard.service）、コンテナが起動する前から遮断しておく。
# 許可する IP は compose.aws.yaml で固定している。
set -euo pipefail

ALLOWED=(172.30.0.10 172.30.0.11) # api, thumbnailer
IMDS=169.254.169.254/32

iptables -N DOCKER-USER 2>/dev/null || true
iptables -N VSL-IMDS 2>/dev/null || iptables -F VSL-IMDS
for ip in "${ALLOWED[@]}"; do
  iptables -A VSL-IMDS -s "$ip/32" -j RETURN
done
iptables -A VSL-IMDS -j DROP

iptables -C DOCKER-USER -d "$IMDS" -j VSL-IMDS 2>/dev/null || iptables -I DOCKER-USER -d "$IMDS" -j VSL-IMDS
# Docker が起動する前でも DOCKER-USER を通るようにする（Docker は起動時に同じジャンプを入れる）
iptables -C FORWARD -j DOCKER-USER 2>/dev/null || iptables -I FORWARD -j DOCKER-USER

iptables -S VSL-IMDS
