#!/bin/bash
# Mac で実行: 週に1回のセキュリティの点検で見るものを、まとめて出す（README の「週に1回のセキュリティの点検」）。
#   aws login --profile vsl してから: deploy/aws/security-check.sh
# 本番のイメージの再スキャンを ECR に頼む以外は、読み取りだけ。CPU機には触れない（止まったままでよい）。
# 出すのは部品の名前・版・数・日時だけ。1つの項目が読めなくても、ほかの項目は続ける。
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 1
export AWS_PROFILE="${AWS_PROFILE:-vsl}" AWS_REGION=ap-northeast-1

section() { printf '\n== %s\n' "$1"; }
failed() { echo "(読めなかった: $1)"; }

section "GitHub: Dependabot の開いているアラート（重さ・部品・ファイル・直った版）"
if alerts="$(gh api --paginate 'repos/{owner}/{repo}/dependabot/alerts?state=open&per_page=100' \
  --jq '.[] | [.security_advisory.severity, .dependency.package.name, .dependency.manifest_path, (.security_vulnerability.first_patched_version.identifier // "直った版なし"), .security_advisory.ghsa_id] | @tsv')"; then
  # experiments/ は本番で動かず、数が多いので、部品ごとの数だけにする
  awk -F'\t' '$3 ~ /^experiments\// { n[$1 "\t" $2]++; next } NF { print; shown = 1 }
    END { if (!shown) print "本番の部品: なし"; for (k in n) print "experiments/\t" k "\t" n[k] "件" }' <<<"$alerts"
else
  failed "gh auth status を確かめる"
fi

section "GitHub: シークレットスキャンの開いているアラート（数）"
gh api 'repos/{owner}/{repo}/secret-scanning/alerts?state=open&per_page=100' --jq length || failed "リポジトリの設定を確かめる"

section "Python（app/uv.lock）"
# 穴があると 0 以外で終わるので、終わり方は見ない
uv audit --project app --locked --preview-features audit-command 2>&1 | grep -vE '^[[:space:]]*$|Advisory information'

section "npm（web/package-lock.json）"
npm --prefix web audit --package-lock-only 2>&1 | grep -v '^$'

section "本番のイメージ（ECR のスキャン）"
# --output text だと --query がページごとに当たって複数行になるので、json で受ける
rev="$(aws ssm list-commands \
  --query "Commands[?starts_with(Comment,'vsl deploy ') && Status=='Success'].Comment | [0]" --output json | jq -r .)"
rev="${rev#vsl deploy }"
if [[ ! "$rev" =~ ^[0-9a-f]{12}$ ]]; then
  # SSM の履歴は30日で消える。そのときは、最後に push したものを本番とみなす
  rev="$(aws ecr describe-images --repository-name vsl/web \
    --query 'sort_by(imageDetails,&imagePushedAt)[-1].imageTags[0]' --output text)"
  echo "(デプロイの履歴がないので、最後に push したイメージを見る)"
fi
echo "リビジョン $rev"
# スキャンの結果は push したときのままで、後から見つかった穴は出ない。頼み直せるのは24時間に1回なので、新しければ飛ばす
for name in app ml web; do
  img=(--repository-name "vsl/$name" --image-id "imageTag=$rev")
  (
    at="$(aws ecr describe-image-scan-findings "${img[@]}" --query imageScanFindings.imageScanCompletedAt --output text 2>/dev/null)"
    if python3 -I -c 'import sys, datetime as d; sys.exit(d.datetime.now(d.timezone.utc) - d.datetime.fromisoformat(sys.argv[1]) < d.timedelta(hours=24))' "$at" 2>/dev/null; then
      aws ecr start-image-scan "${img[@]}" >/dev/null && sleep 5 && aws ecr wait image-scan-complete "${img[@]}"
    fi
  ) || echo "($name の再スキャンに失敗した。下は前回の結果)" &
done
wait
for name in app ml web; do
  aws ecr describe-image-scan-findings --repository-name "vsl/$name" --image-id "imageTag=$rev" --output json |
    jq -r --arg n "$name" '.imageScanFindings
      | "\($n) \(.findingSeverityCounts | tojson)（スキャン \(.imageScanCompletedAt[0:16])）",
        (.findings[] | select(.severity | IN("CRITICAL", "HIGH"))
          | (.attributes | map({(.key): .value}) | add) as $a
          | "   \(.severity) \(.name) \($a.package_name) \($a.package_version)")' || failed "vsl/$name"
done

section "ベースイメージと部品を最後に更新した日"
git log -1 --format='Dockerfile・lockfile: %ad（%h）' --date=short -- app/Dockerfile app/uv.lock web/Dockerfile web/package-lock.json
aws ecr describe-images --repository-name vsl/web --image-ids "imageTag=$rev" \
  --query 'imageDetails[0].imagePushedAt' --output text | sed 's/^/本番のイメージを作った日時: /'

section "PostgreSQL のバックアップ（新しい3つ。時刻は UTC）"
if bucket="$(terraform -chdir=deploy/terraform/main output -raw photos_bucket)"; then
  aws s3api list-objects-v2 --bucket "$bucket" --prefix backups/postgres/ \
    --query 'reverse(sort_by(Contents,&LastModified))[0:3].[Key,Size]' --output text || failed "バックアップの一覧"
else
  failed "terraform の出力"
fi
