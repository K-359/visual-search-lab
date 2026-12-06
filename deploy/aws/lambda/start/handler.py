"""CPU機を起動する Lambda（関数 URL から呼ぶ。ADR 0019）。

iOS ショートカットから POST し、ヘッダー X-VSL-Token に秘密のトークンを入れる。
トークンは SSM パラメータストア（TOKEN_PARAMETER）にあり、呼ばれるたびに読む（作り直してもすぐ反映される）。
返すのは、起動を始めたかどうかだけ。インスタンスの情報は返さない。
"""

from __future__ import annotations

import hmac
import os

import boto3
from botocore.exceptions import ClientError

ec2 = boto3.client("ec2")
ssm = boto3.client("ssm")


def _reply(status: int, message: str) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "text/plain; charset=utf-8"}, "body": message}


def handler(event: dict, context: object) -> dict:
    if event.get("requestContext", {}).get("http", {}).get("method") != "POST":
        return _reply(405, "POST で呼んでください")
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    given = headers.get("x-vsl-token", "")
    expected = ssm.get_parameter(Name=os.environ["TOKEN_PARAMETER"], WithDecryption=True)["Parameter"]["Value"]
    if not given or not hmac.compare_digest(given.encode(), expected.strip().encode()):
        print("トークンが違う")  # トークンそのものはログに出さない
        return _reply(403, "トークンが違います")

    try:
        res = ec2.start_instances(InstanceIds=[os.environ["INSTANCE_ID"]])
    except ClientError as e:
        if e.response["Error"]["Code"] == "IncorrectInstanceState":  # 停止の途中
            print("停止の途中で起動できなかった")
            return _reply(409, "停止の途中です。1分ほど待ってから、もう一度試してください")
        raise
    previous = res["StartingInstances"][0]["PreviousState"]["Name"]
    print(f"起動を要求した（前の状態: {previous}）")
    if previous in ("running", "pending"):
        return _reply(200, "もう動いています")
    return _reply(202, "起動を始めました。2〜3分で使えます")
