# Phase 0b: EC2での性能計測の手順

> 2026-12-07: この手順で作ったロール・インスタンスプロファイル `vsl-bench-ssm` と、デフォルトVPCの SG `vsl-bench` は、使い終わったので削除した。もう一度計測するときは、作り直す

[ロードマップ](../roadmap.md#0b-ec2での性能検証数ドル程度) の3項目を測る。**実際の写真は使わない**（計測用の画像は `bench.py` が合成する）。計測が終わったら、インスタンスはすぐに削除する。

| 測定項目 | 合格基準（仮） | 使うインスタンス |
|---|---|---|
| 2Bのインデックス作成の速さ・ピーク時のVRAM | 3万枚を2時間以内（約4.2枚/秒） | g6.xlarge（NVIDIA L4） |
| クエリのEmbeddingの遅延 | p95 2秒以内 | CPU機の候補（m7g.xlarge、m7i.xlarge） |
| GPU（BF16）とCPU（FP32）のベクトルの一致度 | cos類似度 0.99以上 | g6.xlarge（GPUと、同じ機械のCPUで比べる） |

## 費用の目安

オンデマンド料金（東京、Linux。2026-11-24にPricing APIで確認）:

| インスタンス | vCPU | メモリ | 料金 |
|---|---|---|---|
| g6.xlarge | 4 | 16 GiB | $1.1672/時 |
| m7g.xlarge（Graviton） | 4 | 16 GiB | $0.2108/時 |
| m7i.xlarge（Intel） | 4 | 16 GiB | $0.2604/時 |

GPU機を1時間、CPU機を30分ずつ使うと、EBSとパブリックIPv4を含めて$2程度 [推測]。クレジットの範囲に収まる。

## 進め方の決まり

- **【AWSの変更】** と書いた手順は、AWSに物を作る・消す操作。実行する前に内容を確認する（Claudeに頼む場合も、1つずつ許可する）
- 接続はSSM（Run Command）で行う。SSHを使わず、セキュリティグループのインバウンドは開けない
- 消し忘れに備えて、インスタンスは**起動から4時間で自分で停止し、そのまま削除される**ようにする（`shutdown -h +240` と、停止時の動作「削除」）
- EBSは暗号化し、インスタンスと一緒に削除する
- 作るものには、すべてタグ `project=visual-search-lab` を付ける（[ADR 0016](../decisions/0016-aws-resource-tagging.md)）。同じアカウントの nebou-ogori のリソースには触らない

## 0. 準備（Mac）

```bash
aws login --profile vsl
```

```bash
export AWS_PROFILE=vsl AWS_REGION=ap-northeast-1
```

## 1. SSM用のIAMロールを作る【AWSの変更】（初回だけ）

インスタンスがSSMにつながるための最小限の権限（AWS管理ポリシー `AmazonSSMManagedInstanceCore`）だけを付ける。S3などの権限は付けない。

```bash
aws iam create-role --role-name vsl-bench-ssm --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}' --tags Key=project,Value=visual-search-lab
```

```bash
aws iam attach-role-policy --role-name vsl-bench-ssm --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
```

```bash
aws iam create-instance-profile --instance-profile-name vsl-bench-ssm --tags Key=project,Value=visual-search-lab && aws iam add-role-to-instance-profile --instance-profile-name vsl-bench-ssm --role-name vsl-bench-ssm
```

## 2. インバウンドを開けないセキュリティグループを作る【AWSの変更】（初回だけ）

新しく作ったセキュリティグループは、インバウンドなし・アウトバウンドすべて許可になる。アウトバウンドは、ライブラリとモデルの取得（PyPI・Hugging Face）とSSMに使う。

```bash
VPC=$(aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text) && aws ec2 create-security-group --group-name vsl-bench --description "Phase 0b benchmark (no inbound)" --vpc-id $VPC --tag-specifications 'ResourceType=security-group,Tags=[{Key=project,Value=visual-search-lab}]' --query GroupId --output text
```

表示された `sg-...` を控える。

```bash
SG=sg-xxxxxxxx
```

## 3. GPU機で計測する

### 3-1. 起動する【AWSの変更・課金開始】

AMIは「Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 24.04)」の最新版（NVIDIAドライバー入り。ルートボリュームは75GB）。SSM Agentも入っている [要確認]。

```bash
AMI=$(aws ssm get-parameter --name /aws/service/deeplearning/ami/x86_64/base-oss-nvidia-driver-gpu-ubuntu-24.04/latest/ami-id --query Parameter.Value --output text) && echo $AMI
```

g6.xlarge は ap-northeast-1a と 1c にしかない。サブネットを指定しないと、提供されていない 1d が選ばれることがあるので、AZを指定する。
空き容量がないと `InsufficientInstanceCapacity` になる（2026-11-24には1aと1cの両方で出た）。何も作られないので、時間をおくか、もう一方のAZで試す。

```bash
SUBNET=$(aws ec2 describe-subnets --filters Name=default-for-az,Values=true Name=availability-zone,Values=ap-northeast-1c --query 'Subnets[0].SubnetId' --output text)
```

```bash
ID=$(aws ec2 run-instances --image-id $AMI --instance-type g6.xlarge --subnet-id $SUBNET --iam-instance-profile Name=vsl-bench-ssm --security-group-ids $SG --metadata-options HttpTokens=required,HttpEndpoint=enabled --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":100,"VolumeType":"gp3","Encrypted":true,"DeleteOnTermination":true}}]' --instance-initiated-shutdown-behavior terminate --user-data $'#!/bin/bash\nshutdown -h +240' --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=vsl-bench-gpu},{Key=project,Value=visual-search-lab}]' 'ResourceType=volume,Tags=[{Key=project,Value=visual-search-lab}]' --query 'Instances[0].InstanceId' --output text) && echo $ID
```

SSMにつながるまで待つ（数分）。`Online` と出れば準備完了。

```bash
aws ec2 wait instance-running --instance-ids $ID && until [ "$(aws ssm describe-instance-information --filters Key=InstanceIds,Values=$ID --query 'InstanceInformationList[0].PingStatus' --output text)" = Online ]; do sleep 10; done; echo Online
```

### 3-2. 計測する

```bash
experiments/phase0b/run_remote.sh $ID setup
```

```bash
experiments/phase0b/run_remote.sh $ID env
```

```bash
experiments/phase0b/run_remote.sh $ID throughput --device cuda --max-sides 768,1024,1280 --batch-sizes 4,8,16
```

```bash
experiments/phase0b/run_remote.sh $ID consistency --a cuda:bf16 --b cpu:fp32
```

参考として、GPU機のCPU（Intel）でもクエリの遅延を測る。

```bash
experiments/phase0b/run_remote.sh $ID query-latency --device cpu --dtype fp32
```

結果は `experiments/phase0b/results/` に保存される。

### 3-3. 削除する【AWSの変更・課金終了】

```bash
aws ec2 terminate-instances --instance-ids $ID --query 'TerminatingInstances[0].CurrentState.Name' --output text && aws ec2 wait instance-terminated --instance-ids $ID && echo terminated
```

## 4. CPU機の候補で計測する

m7g.xlarge（Graviton、arm64）と m7i.xlarge（Intel、amd64）で、それぞれ同じ手順を行う。AMIは Canonical の Ubuntu 24.04。SSM Agentが入っている [要確認]。

| 候補 | ARCH |
|---|---|
| m7g.xlarge | arm64 |
| m7i.xlarge | amd64 |

```bash
TYPE=m7g.xlarge ARCH=arm64
```

```bash
AMI=$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/$ARCH/hvm/ebs-gp3/ami-id --query Parameter.Value --output text) && ID=$(aws ec2 run-instances --image-id $AMI --instance-type $TYPE --iam-instance-profile Name=vsl-bench-ssm --security-group-ids $SG --metadata-options HttpTokens=required,HttpEndpoint=enabled --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":40,"VolumeType":"gp3","Encrypted":true,"DeleteOnTermination":true}}]' --instance-initiated-shutdown-behavior terminate --user-data $'#!/bin/bash\nshutdown -h +240' --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=vsl-bench-$TYPE},{Key=project,Value=visual-search-lab}]" 'ResourceType=volume,Tags=[{Key=project,Value=visual-search-lab}]' --query 'Instances[0].InstanceId' --output text) && echo $ID
```

3-1と同じように `Online` になるまで待ってから、計測する。

```bash
experiments/phase0b/run_remote.sh $ID setup
```

```bash
experiments/phase0b/run_remote.sh $ID query-latency --device cpu --dtype fp32 --repeat 3
```

BF16にするとメモリが半分になる。速さと一致度も見ておく。

```bash
experiments/phase0b/run_remote.sh $ID query-latency --device cpu --dtype bf16 --repeat 3
```

```bash
experiments/phase0b/run_remote.sh $ID consistency --a cpu:bf16 --b cpu:fp32
```

終わったら、3-3と同じコマンドで削除する。

## 5. 片付けの確認

インスタンスとボリュームが残っていないことを確かめる。何も表示されなければよい。

```bash
aws ec2 describe-instances --filters Name=tag:project,Values=visual-search-lab Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId' --output text; aws ec2 describe-volumes --filters Name=tag:project,Values=visual-search-lab --query 'Volumes[].VolumeId' --output text
```

IAMロールとセキュリティグループは費用がかからないので、Phase 1まで残してよい。

## 結果の記録

[experiments/phase0b/README.md](../../experiments/phase0b/README.md) の結果ログに書き、CPU機のインスタンスタイプと、本番の入力解像度を決める。
