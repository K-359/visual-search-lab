#!/bin/bash
# Mac で実行: イメージを amd64 でビルドして ECR に push し、配布物（Compose の設定とホスト用のスクリプト）を
# モデル用バケットの deploy/<リビジョン>.tgz に置く。CPU機への反映は deploy.sh で行う。
# コミット済みの状態からだけ作る（イメージのタグに Git のリビジョンを使い、上書きできない設定にしているため）。
#
# イメージに入るファイル（app/src・依存・Dockerfile、web/）を変えていないときは、IMAGES_FROM=<前のリビジョン> を付けると、ビルドせずに前のイメージへ
# 今のリビジョンのタグを付ける（ECR の中だけで済み、数GB の push をしない）。
#   IMAGES_FROM=57e67e1a4c6e deploy/aws/release.sh
#
# 週に1回の更新では OS_UPDATES=1 を付ける。Dockerfile の apt-get upgrade・apk upgrade はビルドキャッシュが残っていると使い回され、
# 新しく出た OS の修正が入らないので、その段だけ作り直す。
#   OS_UPDATES=1 deploy/aws/release.sh
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
export AWS_PROFILE="${AWS_PROFILE:-vsl}" AWS_REGION=ap-northeast-1

[ -z "$(git status --porcelain)" ] || { echo "コミットしていない変更がある"; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker が動いていない（Docker Desktop を起動する）"; exit 1; }
REV="$(git rev-parse --short=12 HEAD)"
tf() { terraform -chdir=deploy/terraform/main output -raw "$1"; }
REG="$(tf ecr_registry)"
MODELS_BUCKET="$(tf models_bucket)"
PHOTOS_BUCKET="$(tf photos_bucket)"

aws ecr get-login-password | docker login --username AWS --password-stdin "$REG"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# イメージの中身を決めるファイル（テストなどは含まない）
IMAGE_INPUTS=(app/Dockerfile app/.dockerignore app/pyproject.toml app/uv.lock app/src web ':(exclude)web/e2e')

# 1つのイメージを作って push し、ダイジェスト付きの名前を出力する。同じリビジョンが push 済みなら作らない
image() {
  local name=$1 ctx=$2
  shift 2
  local digest
  digest="$(aws ecr describe-images --repository-name "vsl/$name" --image-ids "imageTag=$REV" \
    --query 'imageDetails[0].imageDigest' --output text 2>/dev/null || true)"
  if [[ "$digest" != sha256:* && -n "${IMAGES_FROM:-}" ]]; then
    git diff --quiet "$IMAGES_FROM" HEAD -- "${IMAGE_INPUTS[@]}" || { echo "イメージに入るファイルが $IMAGES_FROM から変わっているので使い回せない" >&2; exit 1; }
    echo "=== retag vsl/$name:$IMAGES_FROM → $REV" >&2
    aws ecr put-image --repository-name "vsl/$name" --image-tag "$REV" --image-manifest \
      "$(aws ecr batch-get-image --repository-name "vsl/$name" --image-ids "imageTag=$IMAGES_FROM" \
        --query 'images[0].imageManifest' --output text)" >/dev/null
    digest="$(aws ecr describe-images --repository-name "vsl/$name" --image-ids "imageTag=$REV" \
      --query 'imageDetails[0].imageDigest' --output text)"
  fi
  if [[ "$digest" != sha256:* ]]; then
    echo "=== build vsl/$name:$REV" >&2
    docker buildx build --platform linux/amd64 --provenance=false --sbom=false "$@" \
      -t "$REG/vsl/$name:$REV" --push --metadata-file "$work/$name.json" "$ctx" >&2
    digest="$(jq -r '."containerimage.digest"' "$work/$name.json")"
  fi
  echo "$REG/vsl/$name@$digest"
}

# ml の base は app で作り直したものがキャッシュから使われるので、app にだけ付ける
app_opts=() web_opts=()
if [ -n "${OS_UPDATES:-}" ]; then
  app_opts=(--no-cache-filter base)
  web_opts=(--no-cache-filter web)
fi
# bash 3.2（macOS）は空の配列をそのまま展開すると set -u で止まる
APP_IMAGE="$(image app app --target app ${app_opts[@]+"${app_opts[@]}"})"
ML_IMAGE="$(image ml app --target ml)"
WEB_IMAGE="$(image web web ${web_opts[@]+"${web_opts[@]}"})"
# $(...) の中では set -e が効かない（macOS の bash 3.2 には inherit_errexit がない）ので、
# ビルドに失敗してもここまで来る。ダイジェストのない配布物を置かないよう、ここで確かめる（2026-12-07）
for ref in "$APP_IMAGE" "$ML_IMAGE" "$WEB_IMAGE"; do
  [[ "$ref" == *@sha256:* ]] || { echo "イメージを作れなかった: $ref"; exit 1; }
done
# Docker Desktop の buildx（docker ドライバー）は、push したイメージを Mac の手元にも残す。
# 手元では使わず、ml は1回で 6.5GB あるので消す（ビルドキャッシュは残るので、次のビルドの速さは変わらない。2026-12-08）
for name in app ml web; do
  docker image rm "$REG/vsl/$name:$REV" >/dev/null 2>&1 || true
done

mkdir -p "$work/bundle/host"
cp deploy/compose/compose.yaml deploy/compose/compose.aws.yaml "$work/bundle/"
cp deploy/aws/host/* "$work/bundle/host/"
cat > "$work/bundle/release.env" <<ENV
RELEASE=$REV
ECR_REGISTRY=$REG
MODELS_BUCKET=$MODELS_BUCKET
S3_BUCKET=$PHOTOS_BUCKET
APP_IMAGE=$APP_IMAGE
ML_IMAGE=$ML_IMAGE
WEB_IMAGE=$WEB_IMAGE
ENV
# macOS の拡張属性を入れない（Linux の tar が警告を出すため）
COPYFILE_DISABLE=1 tar --no-xattrs -C "$work/bundle" -czf "$work/bundle.tgz" .
aws s3 cp --only-show-errors "$work/bundle.tgz" "s3://$MODELS_BUCKET/deploy/$REV.tgz"

cat "$work/bundle/release.env"
echo "次: deploy/aws/deploy.sh $REV"
