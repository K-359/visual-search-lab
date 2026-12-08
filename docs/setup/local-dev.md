# Macでの開発（Phase 1）

Phase 1 の構成（[ADR 0014](../decisions/0014-phase1-two-hosts.md)）を、Mac の Docker Compose で動かす手順。
**実際の写真は使わない**。動作確認には合成画像（`experiments/phase0a/data/samples`）やテスト用の写真を使う。

| 動かす場所 | サービス |
|---|---|
| Compose（Docker） | web（:8080）、api、thumbnailer、PostgreSQL、Qdrant |
| Mac 上で直接（MPS を使うため） | query-embedder（:8001）、indexer、import-cli |

原本・サムネイルは、リポジトリ直下の `.data/storage`（git の管理外）に保存する。本番では S3 を使う。

## 準備（初回だけ）

- Docker Desktop を起動しておく
- PostgreSQL のパスワードを作る（`deploy/compose/secrets/` は git の管理外）

```bash
mkdir -p deploy/compose/secrets .data/storage && (umask 077; python3 -c "import secrets;print(secrets.token_urlsafe(32))" > deploy/compose/secrets/postgres_password)
```

- モデル（WeMM-Embedding-2B、約5.4GB）が Hugging Face のキャッシュにあること。なければ次で取得する（リビジョンは `app/src/vsl/config.py` と同じ）

  ```bash
  uv run --project app --extra ml python -c "from huggingface_hub import snapshot_download as s; s('tencent/WeMM-Embedding-2B', revision='bbd6cd4bf52cfc6716f752a2df80b2706720bd95')"
  ```

## 起動

```bash
cd deploy/compose && docker compose -f compose.yaml -f compose.dev.yaml up -d --build
```

別のターミナルで query-embedder を動かす（検索に必要。止めるときは Ctrl-C）。

```bash
HF_HUB_OFFLINE=1 deploy/compose/dev-native.sh python -m vsl.query_embedder --host 0.0.0.0 --port 8001
```

`--host 0.0.0.0` は、Compose の api から `host.docker.internal` で届くようにするため。

## 取り込み → インデックス → 検索

```bash
deploy/compose/dev-native.sh vsl-import upload experiments/phase0a/data/samples --yes
```

サムネイルは thumbnailer が自動で作る。インデックスは indexer を実行する（処理するものがなくなると終了する）。

```bash
HF_HUB_OFFLINE=1 deploy/compose/dev-native.sh python -m vsl.indexer --exit-when-empty
```

ブラウザで http://localhost:8080 を開く。

## テスト

```bash
deploy/compose/dev-native.sh pytest app/tests -q
```

キューと一覧のテストは Compose の PostgreSQL を使う（一時テーブルを使うので、開発用のデータには触れない）。動いていなければ飛ばす。

push と PR のたびに、GitHub Actions でも同じテストと web のビルドを動かす（`.github/workflows/ci.yml`）。CI では `VSL_REQUIRE_DB=1` にして、PostgreSQL のテストを飛ばさずに失敗させる。torch を使う2件は ml を入れないので飛ばされる。

## 片付け

```bash
cd deploy/compose && docker compose -f compose.yaml -f compose.dev.yaml down
```

データ（PostgreSQL・Qdrant）も消すときは `down -v` にし、`.data/storage` も消す。

## 開発用データの作り直し

モデル・前処理・instruction を変えると、query-embedder が使うコレクション名が変わり、検索は「一致しません」のエラーになる（違うベクトル同士を比べないため）。開発中は、Qdrant のコレクションを消し、状態を戻して indexer を実行し直す。

```bash
docker compose -f deploy/compose/compose.yaml exec -T postgres psql -U vsl -c "UPDATE images SET status='thumbnailed' WHERE status='indexed'"
```

本番の作り直し（blue/green）の手順は未実装。

## まだやっていないこと

- S3（`STORAGE_BACKEND=s3`）での動作確認。EC2 にデプロイするときに確かめる
- query-embedder・indexer のコンテナ（`vsl-ml` イメージ）のビルドと動作確認。torch の入れ方（CPU 機・GPU 機）は Phase 0b の後に決める
- IMDS への通信制限（[ADR 0015](../decisions/0015-container-imds-access.md)）。EC2 の構成で行う
- 本番のコレクションの作り直し（新しいコレクションに全件を登録してから、エイリアスを切り替える）
- python・node・nginx のベースイメージのダイジェスト固定（PostgreSQL・Qdrant は固定済み）
