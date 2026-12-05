"""api のアクセスログに、検索クエリ・画像の ID・ファイル名が残らないこと（security.md 投入前チェックリスト）。"""

import logging
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from vsl.api.main import access_log


def test_access_log_keeps_only_route_template(caplog):
    # 本物のアプリは DB が要るので、同じミドルウェアを小さなアプリに付けて確かめる
    app = FastAPI()
    app.middleware("http")(access_log)

    @app.get("/api/search")
    def search(q: str) -> dict:
        return {}

    @app.get("/api/images/{image_id}")
    def get_image(image_id: uuid.UUID) -> dict:
        return {}

    client = TestClient(app)
    with caplog.at_level(logging.INFO, logger="vsl.api"):
        client.get("/api/search", params={"q": "秘密の検索語"})
        client.get("/api/images/12345678-1234-5678-1234-567812345678")
        client.get("/api/秘密のファイル名.jpg")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "GET /api/search 200" in text
    assert "GET /api/images/{image_id} 200" in text
    assert "GET - 404" in text  # どのルートにも合わないときは、パスを残さない
    assert "秘密" not in text
    assert "12345678" not in text
