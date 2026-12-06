"""handler.py のテスト。AWS には接続しない（ec2・ssm を差し替える）。

    cd app && uv run pytest ../deploy/aws/lambda/start
"""

import os

import pytest
from botocore.exceptions import ClientError

os.environ.setdefault("AWS_DEFAULT_REGION", "ap-northeast-1")
import handler  # noqa: E402

TOKEN = "s3cret-token"


class FakeSSM:
    def get_parameter(self, Name, WithDecryption):
        assert Name == "/vsl/start/token" and WithDecryption
        return {"Parameter": {"Value": TOKEN + "\n"}}


class FakeEC2:
    def __init__(self, previous="stopped", error=None):
        self.previous, self.error, self.calls = previous, error, []

    def start_instances(self, InstanceIds):
        self.calls.append(InstanceIds)
        if self.error:
            raise ClientError({"Error": {"Code": self.error, "Message": ""}}, "StartInstances")
        return {"StartingInstances": [{"PreviousState": {"Name": self.previous}}]}


@pytest.fixture
def ec2(monkeypatch):
    monkeypatch.setenv("TOKEN_PARAMETER", "/vsl/start/token")
    monkeypatch.setenv("INSTANCE_ID", "i-0123")
    monkeypatch.setattr(handler, "ssm", FakeSSM())
    fake = FakeEC2()
    monkeypatch.setattr(handler, "ec2", fake)
    return fake


def event(method="POST", token=TOKEN):
    headers = {"X-VSL-Token": token} if token is not None else {}
    return {"requestContext": {"http": {"method": method}}, "headers": headers}


def test_starts_with_correct_token(ec2):
    res = handler.handler(event(), None)
    assert res["statusCode"] == 202
    assert ec2.calls == [["i-0123"]]


def test_already_running(ec2):
    ec2.previous = "running"
    assert handler.handler(event(), None)["statusCode"] == 200


@pytest.mark.parametrize("token", [None, "", "wrong", TOKEN + "x"])
def test_rejects_bad_token_without_starting(ec2, token):
    res = handler.handler(event(token=token), None)
    assert res["statusCode"] == 403
    assert ec2.calls == []


def test_rejects_get(ec2):
    assert handler.handler(event(method="GET"), None)["statusCode"] == 405
    assert ec2.calls == []


def test_stopping_instance(ec2):
    ec2.error = "IncorrectInstanceState"
    assert handler.handler(event(), None)["statusCode"] == 409


def test_other_errors_propagate(ec2):
    ec2.error = "UnauthorizedOperation"
    with pytest.raises(ClientError):
        handler.handler(event(), None)
