# CPU機へのデプロイ（Phase 1）

CPU機（Terraform の `cpu.tf`）で、web・api・thumbnailer・query-embedder・PostgreSQL・Qdrant を Compose で動かす（[ADR 0014](../../docs/decisions/0014-phase1-two-hosts.md)）。

```
Mac                                  AWS                                CPU機
release.sh ── イメージ(amd64) ──────▶ ECR（vsl/app・ml・web）──pull──▶ docker compose up
           └─ 配布物 deploy/<rev>.tgz ▶ モデル用バケット ─────────────▶ /opt/vsl/releases/<rev>
upload-model.sh ── モデルの重み ─────▶ モデル用バケット hf/ ─────────▶ /data/models
deploy.sh ── SSM Run Command ─────────────────────────────────────────▶ host/install.sh
```

| ファイル | どこで動くか | 内容 |
|---|---|---|
| `upload-model.sh` | Mac | Hugging Face のキャッシュにあるモデル（約5GB）をモデル用バケットに置く。初回とモデルを変えたときだけ |
| `release.sh` | Mac | イメージを amd64 でビルドして ECR に push し、Compose の設定とホスト用のスクリプトをまとめてモデル用バケットに置く。タグは Git のリビジョン（12桁）で、上書きできない |
| `security-check.sh` | Mac | 週に1回の点検で見るもの（Dependabot、部品の穴、本番のイメージのスキャン、バックアップ）をまとめて出す |
| `update-packages.sh` | Mac | Python・npm の部品を範囲の中の最新にする。ベクトルを決める部品は止める |
| `deploy.sh <rev>` | Mac | SSM で CPU機に配布物を展開し、`host/install.sh` を実行する |
| `host/install.sh` | CPU機 | IMDS の遮断、シークレットの書き出し、モデルの配置、`docker compose up`、`tailscale serve`（Web 画面の HTTPS と、PostgreSQL・Qdrant の TCP の転送） |
| `gpu-index.sh <rev> [--spot]` | Mac | GPU機を起動テンプレート（`gpu.tf`）から起動し、SSM で `host/gpu-setup.sh` を実行する。g6 → g5 → g4dn の順に、空きのある AZ を探す |
| `host/gpu-setup.sh` | GPU機 | Tailscale への参加（エフェメラル）、シークレットとモデルの配置、イメージの取得、CUDA の確認をして、indexer を systemd の `vsl-index` として動かす |
| `host/gpu-job.sh` | GPU機 | indexer を動かし、未処理の画像がなくなったら GPU機を終了（terminate）する。失敗したときは30分待ってから終了する |
| `host/backup.sh` | CPU機 | PostgreSQL をダンプして、写真用バケットの `backups/postgres/` に置く（[ADR 0018](../../docs/decisions/0018-backup-postgres-only.md)）。`vsl-backup.timer` が起動の15分後と6時間ごとに、`vsl-idle-stop` が止める直前に実行する |
| `host/imds-guard.sh` | CPU機 | api・thumbnailer 以外のコンテナから IMDS への通信を遮断する iptables のルール（[ADR 0015](../../docs/decisions/0015-container-imds-access.md)）。`vsl-imds-guard.service` で Docker より先に入れる |
| `../compose/compose.aws.yaml` | CPU機 | `compose.yaml` への上書き。ECR のイメージをダイジェストで指定し、保存先を S3 にし、api・thumbnailer の IP を固定する |

## 定期的な手入れ

AWS を変える作業（デプロイ、CPU機での操作など）は、Claude に頼むときも1つずつ許可して進める。

| 頻度 | やること | 方法 |
|---|---|---|
| 毎週 | iPhone から写真を足す | Web 画面の「追加」。写真を選ぶ画面の「オプション」で、フォーマットを「現在のフォーマット」、位置情報をオンにする（[写真を足す](#写真を足す毎週)） |
| ときどき | 失敗した写真がないか見る | 「状況」タブ。失敗があれば「再試行」 |
| 毎週 | セキュリティの点検と更新 | Claude Code に「セキュリティチェックをして」と頼む（[週に1回のセキュリティの点検](#週に1回のセキュリティの点検)） |
| 月に1回 | 顔をまとめ直す（ピープル） | 新しい写真に写った、名前のまだない人をまとまりの一覧に出す。CPU機で `sudo touch /run/vsl-keep-awake` を置き、`sudo docker exec vsl-faces-1 python -m vsl.faces cluster` を実行して、目印を消す。名前を付けた顔は動かない。名前のない顔のまとまりの番号は振り直される（[ADR 0025](../../docs/decisions/0025-people.md)） |
| 数か月に1回 | 外付け SSD のオフラインのコピーを新しくする | iPhone から足した写真は、S3 と iPhone にしかない。[photo-export.md](../../docs/setup/photo-export.md) の手順で、新しい分を SSD に書き出す |
| クレジットの終了前 | 終了に備える | 終了後は、止めている間も EBS・S3・ECR の費用がかかる。続けるか、費用を下げるかを決める |

自動で行われていること（手入れは要らない）:

- 使われていなければ30分で止まる（[ADR 0019](../../docs/decisions/0019-start-lambda-and-idle-stop.md)）
- PostgreSQL のバックアップ（起動の15分後、6時間ごと、止まる直前。30日で消える）
- デプロイのときに、使っていない古いイメージを消す
- 新しい写真の顔を探し、名前を付けた人に近い顔は自動で結び付ける（faces。[ADR 0025](../../docs/decisions/0025-people.md)）
- 費用が予算を超えそうなら、アラートがメールで届く
- push のたびに、GitHub Actions でテストと web のビルド

### 週に1回のセキュリティの点検

週に1回、Claude Code に「セキュリティチェックをして」と頼み、次の順で行う（2026-12-30 から。それまでは月1回の更新だけだった）。GitHub の Dependabot のアラート、シークレットスキャン、キーの push を止める機能もオンにしてある。更新の PR を自動で作る機能は使わない。

1. **見る**: `aws login --profile vsl` の後に `deploy/aws/security-check.sh`。Dependabot、Python・npm の部品、本番のイメージ、バックアップをまとめて出す。イメージの再スキャンを ECR に頼むほかは読み取りだけで、CPU機は止まったままでよい。
2. **分ける**: 見つかった穴を、本番で使っている部品・機能に当たるかで分ける。当たらないものや直った版がないものは、理由を付けて待つ。`experiments/` は本番で動かないので、急がない。
3. **部品を上げる**: `deploy/aws/update-packages.sh` で、範囲の中の最新にする。ベースイメージ（`app/Dockerfile`・`web/Dockerfile`）と PostgreSQL・Qdrant（`deploy/compose/compose.yaml`。PostgreSQL は `.github/workflows/ci.yml` も）に新しいものがあれば、タグとダイジェストを書き換える。Qdrant は、今の版で作ったデータを新しい版で開けることを使い捨てのコンテナで確かめる。大きな版の上げは、変わった点を調べてからユーザーと決める。
4. **確かめてコミットする**: Python のテスト、web のビルド、画面の e2e テスト（`web` で `npm run e2e`）を通す。上げる部品がなく OS の修正だけを入れるときは、`git commit --allow-empty` で新しいリビジョンにする（イメージのタグは上書きできないため）。
5. **本番に当てる**: ユーザーの許可を取ってから、`OS_UPDATES=1 deploy/aws/release.sh`、スキャンの確認、バックアップ、`deploy.sh`、動きの確認（[デプロイ](#デプロイ)）。デプロイの前後で、決まった言葉と合成画像のベクトル、写真・顔の件数、検索結果の並びが同じことも確かめる。何も変わらない週は出さない。
6. **CPU機の OS・Tailscale・Docker**: 5 と一緒に許可を取り、`/run/vsl-keep-awake` を置いて、SSM で `sudo dnf check-release-update` を見る。更新があれば `sudo dnf upgrade --releasever=latest -y` の後に再起動し、コンテナと Tailscale が戻ることを確かめる。Amazon Linux 2023 は、AMI の版に固定されていて自動では更新しない [要確認]。
7. **報告する**: 見たもの、当てたもの、待っているもの（理由つき）を短くまとめる。

**ベクトルを決める部品は毎週は上げない。** `torch`・`transformers`・`pillow` などの版が変わると、作ってあるインデックスとベクトルがずれる（[ADR 0017](../../docs/decisions/0017-embedding-model-wemm-2b.md)）。`update-packages.sh` はこれらを今の版に止める。使い方に当たる穴が見つかったときだけ、合成画像でベクトルが変わらないことを確かめて上げる。ずれるなら、インデックスを作り直すかをユーザーと決める。

待っているもの（2026-12-30）:

| 部品 | 内容 | 待っている理由 |
|---|---|---|
| `transformers` 5.2.0 | HIGH 5件 | 悪意のあるモデルの読み込みや、使っていない機能（`serve`・`save_pretrained`・`load_custom_generate`）の穴。リビジョンを固定した1つのモデルだけを、外に通信できないコンテナで使う（GPU機の indexer は外に通信できるが、読むモデルは同じ）。上げるとベクトルがずれる |
| `pillow` 13.0.0 | MODERATE 1件（ImageMath） | ImageMath を使っていない。直った版もない |
| perl（app・ml） | CRITICAL 2件・HIGH 1件 | アプリは Perl を呼ばない。2026-12-30 の更新（`OS_UPDATES=1`）でも残った |
| util-linux（app・ml） | HIGH 4件 | 2026-12-05 の時点で Debian に直った版がなく、2026-12-30 のビルドでも残った |

## 初回だけ行うこと

すべて【AWSの変更】を含む。

1. ECR と、CPU機・GPU機がイメージを取得する権限を作る（`deploy/terraform/main` で `terraform apply`）
2. PostgreSQL のパスワードを SSM パラメータストアに置く。ランダムに作り、画面には出さない

   ```bash
   aws ssm put-parameter --profile vsl --name /vsl/cpu/postgres-password --type SecureString --value "$(openssl rand -base64 33 | tr -d '/+=\n')"
   ```

3. Qdrant の API キーを作り、CPU機と GPU機の両方のパスに置く。PostgreSQL のパスワードも GPU機のパスに写す（GPU機のロールは `/vsl/gpu/*` しか読めないため）

   ```bash
   K="$(openssl rand -hex 32)" && aws ssm put-parameter --profile vsl --name /vsl/cpu/qdrant-api-key --type SecureString --value "$K" && aws ssm put-parameter --profile vsl --name /vsl/gpu/qdrant-api-key --type SecureString --value "$K"; unset K
   ```

   ```bash
   P="$(aws ssm get-parameter --profile vsl --name /vsl/cpu/postgres-password --with-decryption --query Parameter.Value --output text)" && aws ssm put-parameter --profile vsl --name /vsl/gpu/postgres-password --type SecureString --value "$P"; unset P
   ```

4. GPU機用の Tailscale の認証キーを作って置く。管理画面で **Reusable と Ephemeral をオン**にする（GPU機は毎回作り直し、削除されたら tailnet からも消える）。有効期限は最長90日

   ```bash
   read -rs TS_KEY && aws ssm put-parameter --profile vsl --name /vsl/gpu/tailscale-authkey --type SecureString --value "$TS_KEY" && unset TS_KEY
   ```

5. Tailscale の管理画面の **DNS** で、MagicDNS と **HTTPS Certificates** を有効にする。Web 画面を `https://vsl-cpu.<tailnet名>.ts.net` で開くため（`tailscale serve`）
   - 証明書を発行すると、このホスト名は公開の Certificate Transparency ログに載る。tailnet 名がランダムな文字列なら、個人を特定する情報は含まれない
   - Mac の Tailscale の設定で「Use Tailscale DNS settings」をオンにする（オフだとホスト名を引けない）
6. モデルを置く

   ```bash
   deploy/aws/upload-model.sh
   ```
7. CPU機を起動する Lambda のトークンを作り、SSM に置いて、クリップボードに写す（画面には出さない）。iPhone のショートカットに貼る（[起動と停止](#起動と停止)）

   ```bash
   T="$(openssl rand -hex 32)" && aws ssm put-parameter --profile vsl --name /vsl/start/token --type SecureString --value "$T" && printf %s "$T" | pbcopy; unset T
   ```

   貼り終えたら、Mac のクリップボードを空にする（`pbcopy < /dev/null`）。作り直すときは `--overwrite` を付けて同じように実行し、ショートカットも貼り直す

## デプロイ

Docker Desktop を起動しておく。amd64 のイメージを Mac（arm64）でビルドするので時間がかかる。ml のイメージは CUDA 入りの PyTorch を含み、数GBある（GPU機と同じイメージを使う）。

Mac の Docker Desktop は、ほかの開発（iOS シミュレータなど）を邪魔しないよう、次のように絞ってある（2026-12-08）。ml のイメージを作ると、VM が上限までファイルキャッシュでメモリを使い、ビルドキャッシュと手元のイメージのコピーでディスクも 24GB 使っていた。

| 設定 | 値 | 場所 |
|---|---|---|
| メモリ | 4GB | Settings → Resources（`settings-store.json` の `MemoryMiB`） |
| ビルドキャッシュ | 10GB まで（超えたら古い順に消える） | `~/.docker/daemon.json` の `builder.gc.defaultKeepStorage` |
| push したイメージの手元のコピー | 残さない | `release.sh` の最後で消す |

`release.sh` は作業ツリーからビルドするので、実行中は `app/`・`web/` を編集しない（ビルドの途中の変更がイメージに入る）。

```bash
deploy/aws/release.sh
```

push すると ECR が OS のパッケージの脆弱性をスキャンする（基本スキャン。Python のパッケージは対象外 [要確認]）。デプロイの前に結果を見る。

```bash
for r in app ml web; do echo "$r $(aws ecr describe-image-scan-findings --profile vsl --repository-name vsl/$r --image-id imageTag=<リビジョン> --query imageScanFindings.findingSeverityCounts --output json | tr -d ' \n')"; done
```

2026-12-05 の最初の push では、app に HIGH 13件、web に CRITICAL 22件・HIGH 98件が見つかった。ベースイメージ側の更新の遅れが原因で、Debian・Alpine のセキュリティ更新を当て、nginx を公式の 1.30.8 にして直した（cf39493ca92e）。残りは app・ml の HIGH 4件（util-linux。Debian に修正版がまだない）で、web は0件。

CPU機を起動してから、`release.sh` の最後に表示されたリビジョンを指定する。

```bash
aws ec2 start-instances --profile vsl --instance-ids "$(terraform -chdir=deploy/terraform/main output -raw cpu_instance_id)"
```

```bash
deploy/aws/deploy.sh <リビジョン>
```

前の版に戻すときは、`deploy.sh` に前のリビジョンを指定する。ただし次の2点に気をつける。

- ECR には直近5個のイメージしか残らない（`ecr.tf` のライフサイクル）。それより古い版は `release.sh` で作り直す
- マイグレーションは起動時に自動で当たり、戻らない。列を足すだけの変更なら古いコードでも動くが、列の削除や名前の変更の後は、古いコードが動かないことがある

## 起動と停止

[ADR 0019](../../docs/decisions/0019-start-lambda-and-idle-stop.md)。

- **起動**: iPhone のショートカットから Lambda の関数 URL を呼ぶ。Mac からは CLI（`aws ec2 start-instances`）、どちらも使えないときは AWS コンソールのアプリ（「停止」を押す。「終了」は削除なので押さない）
- **停止**: CPU機が5分ごとに確かめ、起動から30分以上たち、API へのアクセスが30分なく、GPU機がオンラインでなく、未処理のサムネイルがなく、CPU機の indexer のインデックス待ちがなく、バックアップ中でなければ、自分で止まる。判断の記録は `journalctl -u vsl-idle-stop`
  - 作業のために止めたくないときは、CPU機で `sudo touch /run/vsl-keep-awake`（再起動すると消える）
  - 今止まるかどうかだけ見るときは `sudo vsl-idle-stop --dry-run`
- **Web 画面からの停止**: 「状況」のタブの「サーバーを停止」。api が `/run/vsl-control/stop-requested` を置き、CPU機の `vsl-stop-request.path` が `vsl-idle-stop --requested` を動かす。GPU機や CPU機の indexer のインデックス作成中、バックアップ中、`/run/vsl-keep-awake` があるときは止めず、理由を画面に出す（[ADR 0020](../../docs/decisions/0020-stop-from-web-ui.md)）

### iPhone のショートカット

関数 URL は `terraform -chdir=deploy/terraform/main output -raw start_url` で表示する（トークンがないと起動できないので、URL 自体は秘密ではない）。

1. 「URL の内容を取得」: URL に関数 URL、方法は **POST**、ヘッダーに `X-VSL-Token` と、初回に作ったトークン
2. 「結果を表示」（「起動を始めました」「もう動いています」などが出る）
3. 「待機」: 150秒
4. 「URL を開く」: `https://vsl-cpu.<tailnet名>.ts.net`

トークンはショートカットの中に保存される。iPhone をなくしたら、トークンを作り直す（初回の手順7を `--overwrite` 付きで実行する）。

## 写真を足す（毎週）

iPhone だけでできる（[ADR 0021](../../docs/decisions/0021-cpu-indexer-for-weekly-uploads.md)）。

1. ショートカットで CPU機を起動する
2. Seek の「アップロード」で写真を選ぶ。**「オプション」で位置情報をオン、フォーマットを「現在のフォーマット」にする**（[理由](#ios-safari-からのアップロード)）。同じ写真は SHA-256 で「重複」になるので、だいたい最近の分を選べばよい
3. サムネイルの後、CPU機の indexer が自動でインデックスを作る。1枚12秒ほどで、100枚なら20分ほど。処理中は画面の上に残りの枚数と見込みの時間が出て、終わると「処理が終わりました」に変わる。処理中は「サーバーを停止」を押せない

「写真」のタブは、EXIF の撮影日時、なければ写真アプリの日付（`file_time`）、それもなければアップロードした日時（日本時間）の新しい順に並ぶ。写真アプリの日付は、SSD から取り込んだ写真について `vsl-import file-times /Volumes/VSL/iphone-export --api https://vsl-cpu.<tailnet名>.ts.net` で送る（SHA-256 と日時だけ。何度実行しても同じ）。iPhone から上げた、撮影日時のない画像（アプリから保存したものなど）は、アップロードした日時で並ぶ
4. 終わると30分で自動で止まる（インデックス待ちが残っているあいだは止まらない）

写真アプリの日付（`vsl-import file-times`）を書き直したときは、検索の年の絞り込みにも反映される（API が Qdrant の `date` も書き直す）。Qdrant を作り直した後などで絞り込みの日付がずれたときは、CPU機で `sudo docker exec vsl-api-1 python -m vsl.payload_sync` を実行する。

## インデックスを作る（GPU機）

全件の作り直しなど、枚数が多いときに使う。CPU機の indexer と同時に動いても、同じ画像を二重に処理しない。

CPU機を起動し、同じリビジョンを `deploy.sh` で反映してから実行する。GPU機の起動から CUDA の確認までは数分で、その後 indexer がバックグラウンドで動く。未処理の画像がなくなると GPU機は自分で終了する（消し忘れの安全装置として、8時間で必ず終了する）。

```bash
deploy/aws/gpu-index.sh <リビジョン>
```

Spot で起動するときは `--spot` を付ける。中断されても、処理中の画像はリースが切れると未処理に戻る。

進み具合は Web 画面か `/api/status` で見る。GPU機のログは、SSM のセッションで `journalctl -u vsl-index -f`。

PostgreSQL と Qdrant は、CPU機の `tailscale serve --tcp` で tailnet にだけ出している。tailnet の自分の端末からは届くので、PostgreSQL はパスワード、Qdrant は API キーで守る。

## バックアップと復元

PostgreSQL のバックアップは、CPU機が動いている間に自動で取る。手動で取るときは、SSM のセッションで次を実行する。

```bash
sudo vsl-backup
```

復元は、CPU機の SSM のセッションで行う。写真用バケットは VPC エンドポイント経由でしか読めないので、Mac からは取り出せない。

```bash
source /opt/vsl/current/release.env && aws s3 ls "s3://$S3_BUCKET/backups/postgres/"
```

```bash
aws s3 cp "s3://$S3_BUCKET/backups/postgres/<日時>.dump" /data/restore.dump && sudo docker exec -i vsl-postgres-1 pg_restore -U vsl -d vsl --clean --if-exists < /data/restore.dump && rm /data/restore.dump
```

Qdrant を失ったときは、インデックス済みの画像を未処理に戻し、GPU機で作り直す（3万枚で数時間・数ドル）。

```bash
sudo docker exec vsl-postgres-1 psql -U vsl -d vsl -c "UPDATE images SET status = 'thumbnailed' WHERE status = 'indexed'"
```

2026-12-05 に CPU機で確かめた（リビジョン 7250e2997a6c）。確認用のテーブルに値を入れてバックアップを取り、値を書き換えてから復元すると、バックアップ時点の値に戻った。ダンプは数KB（写真0枚のとき）。Mac から読むと 403 になり、GPU機のロールも読めない（ポリシーシミュレーターで確認）。

## 2026-12-31 のコミット番号の付け直し

リビジョン 781c7764259d。公開に向かない細かい情報を文書・コメント・コミット文から外すため、履歴を書き換えた。それより前のコミットの番号はすべて変わり、この文書のリビジョンも新しい番号に直した。ECR のタグと CPU機の `/opt/vsl/releases` に残る以前のリリースは、元の番号のまま。動きは変えていない（配信する JS は前のリリースと同じファイル名）。

ECR のスキャンは web が0件、app・ml は CRITICAL 2・HIGH 7・MEDIUM 8。HIGH の2件は glibc の新しい公表分で、前のイメージにも同じ版が入っており、Debian に修正版がまだない。目印を置いてバックアップを取ってからデプロイし、最後に消した。言葉と合成画像のベクトル、件数、検索結果の並びは更新前と同じ。

## 2026-12-30 の写真を拡大するとちらつくのを直す

リビジョン 8c0aac5b2b19。画面だけの変更。画面全体を 1px 下げておく処理（時計の所を押して先頭へ戻るため）が、iPhone の拡大で動いた位置を約0.15秒ごとに戻していた。拡大している間は戻さないようにし、拡大したまま縦横に動かせるようにした。合成画像を使い、iOS シミュレータの Safari で再現と修正を確かめた（ホーム画面のアプリと実機では未確認）。ECR のスキャンは前回と同じ（web は0件）。目印を置いてバックアップを取ってからデプロイし、最後に消した。言葉と合成画像のベクトル、件数、検索結果の並びは更新前と同じ。

## 2026-12-30 の名前を付ける画面から「子ども」の印をなくす

リビジョン 7bfec6c73d4d。印は「代表写真を変える」の画面だけに残した。見比べのときに誤って付いていた印は、API で外した。ECR のスキャンは前回と同じ。目印を置いてバックアップを取ってからデプロイし、最後に消した。

## 2026-12-30 のピープルの代表写真を写りの良さで選ぶ

リビジョン 1cb4d411a340（[ADR 0028](../../docs/decisions/0028-cover-photo-by-looks.md)）。ECR のスキャンは前回と同じ（web は0件）。目印を置いてバックアップ（39.9MB）を取ってからデプロイし、`007_cover.sql` で列を足した。続けて、本人が見比べて選んだ代表を `experiments/cover-trial/register.py` の SQL で登録し、全員が API の代表が選んだ顔と一致した。言葉8個と合成画像1枚のベクトル、写真・顔・人の件数、検索結果の並びは更新前と同じ。

採点は CPU機で1個 約1.1〜1.3秒。全員分で約70分の見込み。採点中のメモリは indexer が約1.1GB で、空きは12GB。プレビューを api から受け取るので、採点中は自動停止しない。採点中に「子ども」の印が変わった人には点を書かず、採点し直した（作りどおり）。

## 2026-12-30 の週1回のセキュリティの点検（1回目）

リビジョン 7c113a93b0be。nginx 1.30.9、Qdrant 1.20.4、python・node・postgres の新しいイメージ、Python の部品 約40個。ECR のスキャンは、web が MEDIUM 6 → 0、app・ml は変わらず CRITICAL 2・HIGH 5・MEDIUM 8（上の「待っているもの」）。

目印を置いてバックアップ（39.9MB）を取ってからデプロイした。すべてのコンテナが入れ替わった。続けて CPU機の OS を 2023.12.20261127 → 2023.12.20261219 に上げ（64個。Important のセキュリティ修正 34件、カーネル 6.18.65、Tailscale 1.106.6）、再起動した。デプロイの後と再起動の後のどちらも、言葉8個と合成画像1枚のベクトル（cos 1.0000000）、写真・顔の件数、検索結果の並びが更新前と同じだった。再起動の後も、faces・query-embedder から IMDS とインターネットに届かないこと、Mac から Tailscale 経由で画面が開くことを確かめた。

## 2026-12-30 のピープルのタブで一覧に戻る

リビジョン 1f6558e88a72。変えたのは web だけだが、Mac のビルドキャッシュが消えていて app・ml も作り直しになり、PostgreSQL と Qdrant 以外のコンテナがすべて入れ替わった。CPU機は起動していたので、目印を置いてバックアップ（39.9MB）とデプロイをし、最後に消した。配信している index.html が新しい JS（`index-BHxW9Wx6.js`）を指すことと、年・ピープル・状況・検索の API が 200 を返すことを確かめた。

ECR のスキャンは、app・ml が CRITICAL 2・HIGH 5・MEDIUM 8（前回は HIGH 4・MEDIUM 2）、web が MEDIUM 6（前回は 0）に増えた。増えたのは perl・sqlite3・nginx で、デプロイ前に動いていたイメージにも同じ版が入っていたので、前回のスキャンの後に公開されたもの。CRITICAL の2件（CVE-2026-151128・151129）は Perl の Module::Load の問題で、アプリは Perl を呼ばない。ビルドのときに `apt-get upgrade` と `apk upgrade` を当てても残ったので、修正版が出たら週1回の更新で取り込む。

## 2026-12-09 のスクロールできない・先頭に戻されるのを直す

リビジョン f1119d9a342e。web のイメージだけが変わった。ECR のスキャンは前回と同じ。CPU機は止まっていたので起こし、目印を置いてバックアップ（39.8MB）とデプロイをし、最後に消した。配信している index.html が新しい JS（`index-iOWXYCBv.js`）を指し、CSS に枠を 2px 高くする棒の指定が入っていることを確かめた。

## 2026-12-09 のスクロール中でもタブを押せるように

リビジョン 5cc004d2482a。web のイメージだけが変わった。ECR のスキャンは前回と同じ（web のスキャンは終わるまで数分かかった）。CPU機は止まっていたので起こし、目印を置いてバックアップ（39.8MB）とデプロイをし、最後に消した。配信している index.html が新しい JS（`index-Bx1wT5CD.js`）を指し、CSS に `overscroll-behavior` が入っていることを確かめた。

## 2026-12-08 のタブバーをなぞって替える

リビジョン af8d3d6372a1。web のイメージだけが変わった。ECR のスキャンは前回と同じ。CPU機は止まっていたので起こし、目印を置いてバックアップ（39.8MB）とデプロイをし、最後に消した。配信している index.html が新しい JS（`index-CPdn6NYL.js`）を指し、CSS に `touch-action` が入っていることを確かめた。

## 2026-12-08 の人のボタンを読み込み中から出す

リビジョン e35f286015b1。web のイメージだけが変わった。ECR のスキャンは前回と同じ。目印を置いてバックアップ（39.8MB）とデプロイをし、最後に消した。配信している index.html が新しい JS（`index-CyDqG5FI.js`）を指し、`/api/people` が 200 を返すことを確かめた。

## 2026-12-08 の絞り込みを1行に

リビジョン 8dd72e08729e。web のイメージだけが変わった。ECR のスキャンは前回と同じ。目印を置いてバックアップ（39.8MB）とデプロイをし、最後に消した。配信している CSS に、横にスクロールする絞り込みの指定が入っていることを確かめた。

## 2026-12-08 の人の絞り込み

リビジョン e78eb72b19c3（[ADR 0027](../../docs/decisions/0027-select-person-to-filter.md)）。ECR のスキャンは前回と同じ。`/run/vsl-keep-awake` を置いてからバックアップ（39.8MB）とデプロイをし、最後に消した。マイグレーションはない。

- `/api/search` は、言葉も人もないと 422、人だけ選ぶと 200 でその人の写真を返した（5件を頼んで5件）。名前と写真は見ていない

## 2026-12-08 の名前で探す・自動の結び付け・直す機能

リビジョン d9956b252c40（[ADR 0025](../../docs/decisions/0025-people.md)）。ECR のスキャンは前回と同じ。デプロイの前のバックアップは 39.8MB（顔のベクトルが入り、3.4MB から増えた）。マイグレーション 006（`face_not_person`）が当たった。

- 本人が大きいまとまりに名前を付けた後で、`vsl.faces assign` で既存の顔を結び付けると、増えたのはごくわずかだった。まとめるときと同じ類似度（0.65）で比べるので、名前の付いた人に近い顔は、まとめた時点でほぼ拾えていた。名前のない顔の大半は、名前を付けていない別の人のまとまりにある
- 作業の途中で CPU機が自動停止した。SSM で作業していても API へのアクセスにはならないため。保守で SSM を使うときは、先に `sudo touch /run/vsl-keep-awake` を置き、終わったら消す
- release.sh の後、手元に push したイメージのコピーは残らず、ビルドキャッシュは 7.1GB（上限 10GB）だった

## 2026-12-08 のピープル（顔の処理）

リビジョン e7a6c9442b5f（[ADR 0025](../../docs/decisions/0025-people.md)・[0026](../../docs/decisions/0026-faces-worker-without-aws.md)）。ECR のスキャンは前回と同じ（OpenCV を足しても増えていない）。デプロイの前に `vsl-backup` でバックアップした（3.4MB）。マイグレーション 004（`faces`）・005（`people`）が当たった。最初に作った fba3094 の ml イメージは、ビルド中にコミット前のファイルが入ったおそれがあるので使っていない。

- faces は約3万枚を約1時間10分で処理した（約8.5枚/秒、CPU機）。処理中は自動停止しなかった。最初の数十枚は faces が api より先に動いて `ConnectError` になり、`vsl.faces retry` で探し直した（直した: d76bc44。次のリリースで反映）
- まとめる対象（プレビューで短辺 40px 以上・スコア 0.9 以上）は、見つけた顔の約3割
- しきい値を比べた（`vsl.faces cluster --sweep`、1回 5〜14秒）。類似度 0.5・min_samples 3 では顔の85%が1つのまとまりになった（似た顔が鎖のようにつながる）。0.65・5 では細かく分かれ、約3割の顔はまとまらなかった。0.65〜0.70 で大きいまとまりの大きさがほとんど変わらないので、別の人は混ざっていないと見ている [推測]。0.65・5 で書き込み、既定値にした
- 顔の写真・切り抜きは見ていない。`/api/people` が 200 で、まとまりを60個返し、ベクトルを含まないことだけを確かめた

## 2026-12-08 の場所で探す

リビジョン 2c48218b54cf（[ADR 0024](../../docs/decisions/0024-search-by-place.md)）。ECR のスキャンは前回と同じ。デプロイの前に `vsl-backup` で PostgreSQL をバックアップした。デプロイでマイグレーション 003（`place_country`・`place_admin1`）が当たり、`payload_sync` で場所を付けて Qdrant に写した（97秒）。

- 位置情報のある写真のほぼすべてに都道府県・国を付けた。付けられなかったのは、どの州県からも10km 以上離れた場所 [推測]
- すべての場所で、PostgreSQL の枚数と Qdrant を場所で絞った件数が一致した。場所なしの件数も合った
- 「沖縄の海」「京都の紅葉」は、場所の写真を先に並べた（0.4〜1.9秒）。「海」は場所を読まず、`no_place=true` でも読まない。どの場所かの内訳と写真は見ていない

## 2026-12-08 の画像で探す

リビジョン ee7e6f9ea895。ECR のスキャンは前回と同じ。Mac から合成画像を `/api/search/image` に送って測った（結果は件数だけ見た）。

| 画像 | 全体 | うち Embedding |
|---|---|---|
| 400×300（41KB）の1回目 | 4.9秒 | 4.5秒（画像の推論の初回の準備） |
| 400×300 の2回目 | 0.87秒 | 0.74秒 |
| 4032×3024（3.7MB） | 22.3秒・22.5秒 | 9.7秒・9.8秒 |

- 4032×3024 では、残りの約12秒が画像を送る時間だった。Mac と CPU機の Tailscale は直接つながらず、東京の中継（DERP）を通っていた（`tailscale ping` で確認）
- そこで、画面で送る前に長辺を 1280px（MAX_SIDE と同じ）に縮めるようにした。モックでは 4032×3024 の 11.5MB が 1280×960 の 0.57MB になった
- 画像でないものは 400。画像で探した直後の文字の検索は 0.40秒
- 縮める修正を出した（49948121bc64）。画面が縮めた後と同じ 1280×960（161KB）の画像を送ると、全体で 9.4〜9.9秒（Embedding 9.2〜9.8秒）になり、送る時間はほぼなくなった

## 2026-12-08 の年とスクショの絞り込み

リビジョン 9d14e0a2bb87。ECR のスキャンは前回と同じ（app・ml が HIGH 4件・MEDIUM 2件、web は0件）。デプロイの後、CPU機で `docker exec vsl-api-1 python -m vsl.payload_sync` を実行し、Qdrant の全件に `date` を書き足した（76秒。ベクトルは変えていない）。

- `/api/years` は年ごとの枚数を返し、合計は全件と一致した
- すべての年で、PostgreSQL の年ごとの枚数と、Qdrant を年で絞った件数が一致した。スクショを除いた件数も合った
- 「海」の検索は、絞り込みなし・2024年・スクショを除く・両方で60件ずつ（約0.23秒）、1999年は0件。似た写真も2024年で絞って30件。写真と名前は見ていない

## 2026-12-08 の似た写真を探す

リビジョン b34a2fdf8aad。ECR のスキャンは、app・ml が HIGH 4件（util-linux。Debian に修正版がまだない）・MEDIUM 2件で、web は0件。Mac から、インデックス済みの写真1枚で `/api/images/{id}/similar?limit=30` を呼ぶと、30件が 56ms で返り、その写真自身は含まれなかった（スコアは 0.79〜0.66）。存在しない ID は 404。写真と名前は見ていない

## 2026-12-08 のディスクと監視

- CPU機の `/data`（40GB）は 20GB 使っていて、Docker のイメージ23個のうち、動いているのは5個だけだった。古いイメージがデプロイのたびにたまっていた（ml は1個 6.5GB で、下の層は共有）
- `install.sh` で、コンテナの起動後に `docker image prune --all` を実行するようにした（241c8cc31be1）。デプロイで 6.6GB が消え、`/data` は 13GB 使用・28GB 空きになった。イメージは動いている5個だけ
- 写真の原本は S3 にあり、PostgreSQL と Qdrant は合わせて 0.6GB なので、これでディスクは増え続けない
- Prometheus などの監視は入れない。CPU機は使う時だけ動き、メモリにも余裕がないため。止め忘れは自動停止と予算アラート、コンテナの停止は `restart: unless-stopped`、インデックスの失敗は「状況」タブで気づける

## 2026-12-08 のバックアップの確認と起動時間

リビジョン 92a7f16866ef で確かめた（止める直前のバックアップは 1f506563a8b3）。

- **起動から検索できるまで55秒**: 起動の命令から、running まで17秒、画面と `/api/status` が24〜25秒、検索が55秒（query-embedder のウォームアップを待つ）。2回目の検索は0.40秒
- **今のデータで戻せることを確かめた**: `vsl-backup` でダンプ（3.3MB、1秒）を取り、S3 から取り出して、同じ PostgreSQL の中の別の DB（`vsl_restore_check`）に戻した（2秒）。本番の DB と比べて、表とマイグレーションの一覧、画像の件数（すべて indexed）、状態ごとの件数、撮影日時と写真アプリの日付の件数、sha256 の一覧のハッシュ、最後の更新時刻が一致した。確かめた後、`vsl_restore_check` と一時ファイルは消した
- S3 には10個のダンプがあった（30日で消える）
- 気づいたこと: バックアップは起動の15分後と6時間ごとなので、最後に使ったときの変更は、次に起動するまでバックアップされない。12-07 の写真アプリの日付の書き込み（10:27 UTC）は、その前の 10:00 のダンプに入っておらず、今回の手動のダンプで初めて入った
- 直した（1f506563a8b3）: `vsl-idle-stop` が止める直前に `vsl-backup.service` を実行する（失敗しても止める）。Web 画面と同じ `POST /api/system/stop` で止めると、02:26:08 UTC にバックアップが始まり、1秒でダンプを置いてから停止した（次の起動で `journalctl -b -1 -u vsl-backup` と S3 の一覧で確認）

## 2026-12-07 の新しい UI

リビジョン 92a7f16866ef。下に浮かぶすりガラスのタブバー、Liquid Glass 風のボタン、上に留まる検索欄、黒の全画面の写真の画面にした（ガラスの作りは自分の別のアプリを参考にした）。文字の大きさはそのアプリと同じ 1.25 比にそろえた。手元の合成データでライト・ダークを確かめてから反映し、ユーザーが iPhone で見て問題がなかった。

## 2026-12-07 の写真アプリの日付

撮影日時（EXIF の DateTimeOriginal）のない画像がある（ほとんどがアプリから保存した、EXIF のない JPEG）。「写真」のタブを撮影日時の順にすると、これらをどこに並べるかが決まらない。

SSD のファイルの更新日時（ハッシュのキャッシュ `iphone-export.vsl-hashes.jsonl` の `mtime`）を、日本時間として撮影日時と比べた。ファイル名と日時だけを見て、画像は開いていない。

| 対象 | 結果 |
|---|---|
| 撮影日時のある写真 | 更新日時との差は 99.9% が2秒以内、100% が1分以内。イメージキャプチャは写真アプリの日付を更新日時にしている |
| 撮影日時のない画像 | 更新日時は、アプリから保存した日と思われる（写真アプリでも同じ日に並ぶはず [推測]） |

そこで `images.file_time`（マイグレーション 002）を足し、import-cli の `file-times` で SHA-256 と日時を送るようにした。

リビジョン 452ad946fe55 で反映し、Mac から `file-times` を実行した。全件を書き込んだ（未登録の分は除外リストの写真と同じ数）。「写真」のタブの一覧を最後までたどると全件が1回ずつ返り（1ページ200件で約0.18秒）、撮影日時のある写真は新しい順に並び、撮影日時のない画像はその間に入った。

**分かっている制限**: 写真アプリの「日付と時刻を調整」で直した日付は入っていない。直した日付は写真アプリのデータベースにだけあり、イメージキャプチャは元の日付で書き出すため [推測]。アプリから一括で保存し、後で写真アプリで日付を直した画像がこれにあたる。Mac の写真アプリには iPhone のライブラリがないので、直した日付を取り出す手段がない。検索には影響せず、「写真」のタブの並びと、今後の撮影日での絞り込みに影響する。2026-12-07 に、このままにすると決めた。

## 2026-12-07 の CPU機の indexer とウォームアップ

リビジョン a0e51350e718。`release.sh` は約1時間かかり（ml イメージの作成と送信）、そのあいだに CPU機が止まっていたので、起動してから `deploy.sh` で反映した。

| 確認 | 結果 |
|---|---|
| ウォームアップ | 起動直後（ページキャッシュが空）の query-embedder で 19.9 秒。起動後の最初の検索は **0.37 秒**（これまでは約20秒）、2回目以降は約0.3秒 |
| CPU機の indexer | モデルの読み込み 6.4 秒。原本は api から（api のログに `/original` が4件）。メモリは待機中 1.3GB |
| 合成画像4枚（HEIC 2枚・JPEG 2枚、4284×5712） | Mac から上げて、約1分ですべて indexed（サムネイル約15秒、インデックス約45秒、0.09枚/秒）。「赤い丸」「青い四角」「緑の三角」「黄色い星」で、どれも1位に出た |
| indexer の通信 | IMDS・インターネット・S3 には届かず、api（`/api/healthz`）にだけ届いた |
| 自動停止の判断に使う値 | `vsl-indexer-1` は Running、インデックス待ちは0。「インデックスを作成中」で止まらないことは、待ちが残っている状態ではまだ確かめていない（4枚は1分で終わった） |
| manifest | `application/manifest+json` で返るようになった |
| 片付け | 合成画像4枚は `vsl-import purge` で消した（件数は元に戻った） |
| iPhone からの重複 | SSD から取り込み済みの写真を iPhone の Safari から「現在のフォーマット」で上げると「重複」になった（SHA-256 が一致し、何も変わっていない）。フォーマットを選ばずに上げた2枚は JPEG に変換されて「新規」になり、CPU機の indexer で indexed になった。この2枚は `vsl-import purge` で消した（件数は元に戻った） |

## 2026-12-07 の CPU でのインデックス作成の計測

リビジョン dfb3f2024f08 の CPU機（m7i.xlarge）で、ml イメージの使い捨てコンテナ（ネットワークなし）を動かした。合成画像（4284×5712、HEIC 6枚・JPEG 6枚）、bf16、torch のスレッド2、長辺1280px。スクリプトは SSM で送った（リポジトリには入れていない）。

| 項目 | 結果 |
|---|---|
| モデルの読み込み | 4.7秒（RSS 2.8GB） |
| 読み込み・縮小（1枚） | HEIC 0.82秒、JPEG 0.19秒 |
| 最初の2枚 | 35.1秒（準備の時間を含む） |
| Embedding（12枚） | 139.9秒、**11.7秒/枚** |
| 100枚の見込み | 約21分（読み込みを重ねないとき） |
| メモリ | 最大 RSS 5.8GB。ほかのコンテナを合わせても available は 13.7GB |

- 週に100枚ほどなら CPU機で足りるので、CPU機でも indexer を動かすことにした（ADR 0021）
- 最初の計測は、合成画像を作る部分の配列の大きさの誤りで止まった。2回目では、モデルの読み込みの進捗表示が SSM の出力の上限（24,000文字）を超えたので、結果は CPU機の SSM エージェントの記録（`/var/lib/amazon/ssm/.../stdout`）から読んだ

**起動後の最初の検索が遅い理由**も分かった。起動から5分たっても、query-embedder のメモリは 0.9GB だった（bf16 の重み全体は約3.8GB）。モデルの重み（`/data/models`、5.1GB）は使われたときに初めてディスクから読まれ、止めるとページキャッシュは消える。計測のコンテナが重みを使うと、ページキャッシュは 1.7GB から 4.9GB に増えた。最初の検索では、重みを EBS（gp3、125MB/秒）から読む時間と、最初の推論の準備の時間が重なる。query-embedder が起動してすぐに1回推論するようにした（ADR 0021）。

## 2026-12-07 の Web 画面からの停止・横スワイプ・アプリの名前

リビジョン dfb3f2024f08。

| 確認 | 結果 |
|---|---|
| 停止の仕組み | `/run/vsl-control` は 10001 の持ち物で、api のコンテナから書ける。`vsl-stop-request.path` が動いている |
| 断られるとき | `/run/vsl-keep-awake` を置いて `POST /api/system/stop` を呼ぶと、「今は停止できません（保守の作業中…）」が返り、止まらなかった |
| 止まるとき | iPhone の「状況」のタブの「サーバーを停止」で、CPU機が止まった（16:21 に stopped を確認） |
| 横スワイプ | iPhone で、写真の画面から左右のスワイプで前後に移れた |
| アプリの名前とアイコン | ホーム画面に追加し直すと「Seek」と新しいアイコンになった。manifest は `application/octet-stream` で配信されている（iOS は HTML の設定を使うので影響はない。次のリリースで直す） |

- 最初のリリース（84fe10429707）は、Docker Desktop が止まっていてイメージを作れなかったのに、`release.sh` がダイジェストの空の配布物を置き、デプロイが step 4 で失敗した（前のリリースは動き続けた）。`$(...)` の中では `set -e` が効かないため。Docker の確認とダイジェストの確認を足した（dfb3f20）

## 2026-12-06 の起動用 Lambda と自動停止

リビジョン 7a89dbcba654。

| 確認 | 結果 |
|---|---|
| 関数 URL | GET は 405、POST でトークンなし・違うトークンは 403。どちらも CPU機は止まったまま |
| Lambda のロール | ポリシーシミュレーターで、CPU機の `StartInstances` とトークンの読み取りだけが許可。ほかのインスタンスの起動、CPU機の停止・削除、`RunInstances`、`/vsl/cpu/*` と原本の読み取りは拒否 |
| 自動停止の判断 | `--dry-run` で、起動から30分たっていない・API へのアクセスあり・`/run/vsl-keep-awake` ありは「使用中」、healthz だけなら「使われていない」 |
| 自動停止 | 22:47 に起動し、最後の API へのアクセスは 22:50。23:20 は「直近30分にアクセスあり」で、23:27 に自分で止まった（EC2 の状態の理由は User initiated） |
| iPhone のショートカット | 12-07 16:00 に実行し、「起動を始めました」と表示され、検索できた。CloudTrail には `vsl-start` のロールによる `StartInstances` が残った |

- `terraform apply` の途中で、関数 URL の公開の許可を `aws_lambda_permission` でも足していたため、プロバイダーが自動で付ける許可と同時に更新しようとして 409 で失敗した。`aws_lambda_permission` を外した（7a89dbc）
- GPU機がオンラインのとき・サムネイルの作成中の判断は、次に GPU機を動かすときに確かめる
- 確認の間隔は5〜6分（`OnUnitActiveSec` は前回の実行が終わってから数えるため）
- ADR 0019 の「結果・影響」に、CPU機が固まったときに気づくための請求のアラートは「未設定 [要確認]」と書いたが、誤りだった。予算のアラート（クレジットを除いて集計）は設定済み（[aws-account.md](../../docs/setup/aws-account.md)。2026-12-07 に確認）

## 2026-12-06 の全件の取り込み

リビジョン dc0fdb20dd25。Mac から、SSD の書き出し（[photo-export.md](../../docs/setup/photo-export.md)）を取り込んだ。

```bash
cd app
caffeinate -is uv run vsl-import upload /Volumes/VSL/iphone-export \
  --exclude /Volumes/VSL/exclude/exclude.jsonl --api https://vsl-cpu.<tailnet名>.ts.net --yes
```

| 確認 | 結果 |
|---|---|
| 件数 | 約3万枚。重複と、除外リストの写真（すべてが一致）を除いて送った。失敗0件。もう一度 `--dry-run` すると「これから送る 0 枚」 |
| 送信 | 約5時間15分。速さは最初から最後まで約22Mbps で一定だった。Mac と CPU機が直接つながらず、Tailscale のリレー（DERP、東京）を経由していたため [推測]。ネットワークの NAT が原因と考えられる [推測] |
| サムネイル | 送信より遅く（1分あたり約170枚）、最後の小さい写真がまとめて届いた分が残り、すべてできたのは 16:20。失敗0件 |
| インデックス | g6.xlarge（L4、bf16）1台で始めたら1分あたり約117枚で、GPU機の CPU 使用率は約25%（4 vCPU のうち1コア）。indexer が原本の取得と HEIC のデコードを1スレッドで行っているのがボトルネック。途中で g4dn.xlarge（T4、fp16。g6 に空きがなかった）を1台足し、2台で1分あたり約140〜190枚（大きい写真が続くと落ちる）。約5時間で、すべてが indexed、失敗0件、GPU機は2台とも終了していた |
| GPU機のロール | 2台とも `gpu-setup.sh` の自己確認で、原本への書き込み・削除、サムネイルの読み取り、CPU機のパラメータの読み取りが拒否され、原本の一覧は許可された |
| 検索 | 約3万枚に対して約0.32秒（クエリの Embedding が約0.27秒）。長く使っていなかった後の最初の1回だけ約20秒かかった |

- GPU機を2台にしたのは、キューが `FOR UPDATE SKIP LOCKED` で写真を取り合わないため。オンデマンドの G 系の上限は 8 vCPU で、xlarge（4 vCPU）2台がちょうど収まる
- 写真の中身は開いていない。確かめたのは件数・速さ・検索の応答時間だけ
- この後、indexer の原本の取得・デコードを複数のスレッド（`--load-threads`、既定は vCPU 数）で並列にし、次のバッチの読み込みを Embedding と重ねるようにした。GPU機ではまだ速さを測っていない

## 2026-12-06 の Phase 1 の残りの確認

リビジョン dc0fdb20dd25。合成画像（4032×3024、撮影日時と架空の位置情報の EXIF 付き。JPEG 3枚・HEIC 2枚）と、iPhone で撮ったテストの写真を使った。

### 画像配信の性能（Mac から Tailscale のリレー経由）

| 種類 | 1回目 | 2回目以降（中央値） | サイズ |
|---|---|---|---|
| サムネイル | 44ms | 43ms | 2KB |
| プレビュー | 54ms | 55ms | 26KB |
| 原本 | 2.25秒 | 2.19秒 | 2.4MB |

- 検索結果の1画面分（サムネイル30枚を6並列）は 0.23〜0.33秒、一覧（60件）は 21ms
- 合成画像は単純なので、サムネイルが本物の写真より小さい。本物ではその分遅くなる [推測]
- 原本はリレー経由で約9Mbps。写真を開くとまずプレビューを出すので、普段使いには困らない
- サムネイルとプレビューに位置情報の EXIF が残っていないことを確かめた（N-07）

### iOS Safari からのアップロード

写真を選ぶ画面の「オプション」で結果が変わる。

| オプション | 形式 | 位置情報 | 撮影日時 |
|---|---|---|---|
| 既定（位置情報オフ、フォーマット「自動」） | JPEG に変換（`IMG_0001.jpeg`） | なし | あり |
| 位置情報オン、フォーマット「現在のフォーマット」 | HEIC のまま（`IMG_0001.heic`） | あり | あり |

- どちらも大きさは変わらない
- 既定では変換のたびに中身が変わり、同じ写真を2回上げると SHA-256 が違う2件になった。Web から変換して上げた写真には、重複の判定（F-03）も除外リストも効かない。同じ写真を後で import-cli で取り込むと2件になる
- iPhone から上げるときは、「オプション」で位置情報をオン、フォーマットを「現在のフォーマット」にする
- 2026-12-07 に、SSD から取り込み済みの写真を「現在のフォーマット」で上げると「重複」になることを確かめた。SSD（イメージキャプチャ）から取り込んだものと1バイトも違わない

### 完全削除（F-11）

`vsl-import purge`（除外リストは一時ファイル）で、合成画像5枚とテストの写真3枚を消した。API は 404 を返し、件数は元に戻り、S3 の原本・サムネイル・プレビューは CPU機からも 404 になった（削除マーカー。古いバージョンは30日で消える）。CLI は8件を除外リストに追加した。CPU機のロールは `s3:ListBucketVersions` を持たないので、古いバージョンの一覧は見られない。Qdrant からの削除は、どれもインデックス前だったので今回は通っていない（2026-11-24 に Mac で、12-05 に AWS で、インデックス済みの合成画像で通っている）

## 2026-12-05 の GPU機での初回のインデックス作成

リビジョン 57e67e1a4c6e。g6.xlarge（L4）に空きがあり、1a で起動できた（オンデマンド）。

| 確認 | 結果 |
|---|---|
| 準備 | 起動から indexer の開始まで約4分40秒（Tailscale への参加、モデル 5.1GB とイメージ 3.4GB の取得、CUDA 13.2 の確認） |
| インデックス | 合成画像4枚（赤い円・青い四角・緑の三角・黄色い星）が数十秒で indexed になり、GPU機は自分で終了した。エフェメラルなので tailnet からも消えた |
| 検索 | 「赤い丸」「青い四角」「緑の三角形」「黄色い星」で、それぞれ正しい画像が1位（スコア 0.47〜0.61、2位は 0.29〜0.35）。約0.26秒 |
| Qdrant | tailnet からキーなしでつなぐと 401 |
| GPU機のロール | GPU機が先に終了したので、IAM のポリシーシミュレーターで確かめた。原本の読み取りは許可、原本の書き込み・削除とサムネイルの読み取りは拒否。`/vsl/cpu/*` のパラメータは明示的に拒否、ECR は `vsl/ml` だけ。バケットポリシー（VPC エンドポイント）を含む実機での確認は、次に GPU機を動かすときに行う |

確認の後、合成画像は完全削除した。

## 2026-12-05 の初回デプロイの結果

リビジョン cf39493ca92e。`deploy.sh` は約10分（ml のイメージ 3.4GB とモデル 5.1GB の取得を含む）。

| 確認 | 結果 |
|---|---|
| コンテナ | 6個とも起動（indexer は GPU機用なので起動しない）。`/data` の使用量は 13GB |
| IMDS | 各コンテナのネットワーク（`nsenter`）からトークンを要求した。api（`.10`）・thumbnailer（`.11`）だけ 200 で、web・query-embedder・PostgreSQL・Qdrant は遮断。`systemctl restart docker` の後も同じ |
| query-embedder | モデル用バケットから置いた重みを、オフラインで読み込んで起動した |
| Mac から | `https://vsl-cpu.<tailnet名>.ts.net` で Web 画面（200）、`/api/healthz`、`/api/search` が応答。検索は2回目以降 約0.3秒（クエリのベクトル化 約230ms）。写真はまだ0枚 |

続けて確かめたこと:

| 確認 | 結果 |
|---|---|
| ホストの再起動 | `vsl-imds-guard`・Docker・Tailscale が起動し、コンテナ6個が自動で起動した。遮断のルールも同じで、api・thumbnailer だけが IMDS に届いた。`tailscale serve` の設定も残った |
| S3 への保存 | 合成画像（1600×1200 の JPEG、写真ではない）を Mac から `/api/images` に送った。原本が S3 に置かれ、数秒で thumbnailer がサムネイル（400×300）とプレビューを S3 に置いた。API 経由で取り出した原本の SHA-256 は送ったものと一致した |
| 完全削除 | `DELETE /api/images/{id}` で、PostgreSQL の行が消え、S3 の3つのキーに削除マーカーが置かれた（古いバージョンは30日で消える） |

インデックス作成（indexer）は GPU機で行うので、まだ確かめていない。

2026-12-05 には、AWS の権限を持たないコンテナの外への通信を止めた（リビジョン dc0fdb20dd25）。各コンテナのネットワークから試すと、PostgreSQL・Qdrant・web・query-embedder はインターネット・S3・IMDS のどれにも届かず、api・thumbnailer だけが届いた。web から api へのコンテナ同士の通信、Mac からの Web 画面・検索・Qdrant（キーなしで 401）・PostgreSQL の TCP は、これまでどおりだった。Docker を再起動してもルールは残った。

## 起動後に確かめること

security.md の投入前チェックリストの項目。

- api・thumbnailer からは IMDS に届き、web・query-embedder・PostgreSQL・Qdrant からは届かない。後者はインターネットにも届かない
- Docker を再起動しても、ホストを再起動しても、遮断が残る
- iPhone と Mac から `https://vsl-cpu.<tailnet名>.ts.net` を開ける
