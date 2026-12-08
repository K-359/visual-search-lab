# 手元の Kubernetes（学習用）

本番は Docker Compose のまま運用し、Kubernetes は Mac の kind で学ぶ（[ADR 0022](../../docs/decisions/0022-keep-compose-learn-kubernetes-locally.md)）。ここのマニフェストは本番にデプロイしない。本番の写真やデータも使わない。

## 動かし方

```bash
kind create cluster --config deploy/k8s/kind.yaml      # クラスタ「vsl」を作る（kubectl の接続先も kind-vsl になる）
docker build -t vsl-web:dev web                        # web のイメージを作る
kind load docker-image vsl-web:dev --name vsl          # イメージをクラスタのノードに渡す
kubectl apply -f deploy/k8s/namespace.yaml -f deploy/k8s/api.yaml -f deploy/k8s/web.yaml
kubectl -n vsl port-forward svc/web 8080:80            # http://localhost:8080 で開ける
```

片付けは `kind delete cluster --name vsl`。

## 今あるもの

| ファイル | 中身 |
|---|---|
| `kind.yaml` | クラスタの設定（ノード1台） |
| `namespace.yaml` | Namespace `vsl` |
| `web.yaml` | web の Deployment（Pod 2つ）と Service |
| `api.yaml` | api の Service だけ（Deployment はまだない。`/api/` は 502 になる） |

## 学んだこと

### 2026-12-08: クラスタを作り、web を動かす

- **Deployment → ReplicaSet → Pod**: Deployment を書くと、ReplicaSet が作られ、それが Pod を作る。Pod のひな形を変えるたびに新しい ReplicaSet ができ、古い方は Pod 0 個で残る（ロールバックに使う）
- **イメージの渡し方**: kind のノードは Docker の中のコンテナなので、Mac の Docker にあるイメージは見えない。`kind load docker-image` で渡す。タグが `latest` でなければ、取りに行かずにノードのものを使う（`imagePullPolicy: IfNotPresent`）
- **`runAsNonRoot` と名前のユーザー**: イメージの `USER nginx` のように名前で書かれていると、Kubernetes は root でないことを確かめられず、`CreateContainerConfigError` になる。`runAsUser: 101` と番号で指定する
- **Service と DNS**: Service を作ると、クラスタの中で `api`（同じ Namespace）や `api.vsl.svc.cluster.local` という名前で引ける。振り分け先の Pod がなくても名前は引ける。web の nginx は起動時に `api` を引くので、Service がないと `host not found in upstream "api"` で落ちる（CrashLoopBackOff）
- **ローリングアップデート**: 新しい Pod が Ready にならない間は、古い Pod を消さない。壊れた版を入れても、画面は止まらない
- **自動復旧**: Pod を消すと、ReplicaSet が数を戻すために、すぐ新しい Pod を作る
- **port-forward は Pod 1つにつなぐ**: `port-forward svc/web` でも、始めたときに Service から Pod を1つ選んでつなぎ続ける。その Pod を消したら `lost connection to pod` で切れた。Service のように Pod をまたいで振り分けるわけではない
- **調べ方**: `kubectl get pods` で状態、`kubectl get events` や `kubectl describe pod` で理由、`kubectl logs` でコンテナの出力を見る
