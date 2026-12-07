"""CPU機を止めるよう頼む（ADR 0020）。

API は目印のファイル `stop-requested` を置くだけで、止めるかどうかは CPU機（vsl-idle-stop --requested）が決める。
CPU機は結果を `result` に書く: `stopping`（止める）か、`busy: <理由>`（止めない）。
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

REQUEST = "stop-requested"
RESULT = "result"


def request_stop(control_dir: Path, timeout: float = 10.0, poll: float = 0.25) -> tuple[bool | None, str]:
    """(止まるか, 画面に出す文) を返す。timeout までに結果が来なければ、止まるかは None。"""
    result = control_dir / RESULT
    result.unlink(missing_ok=True)
    (control_dir / REQUEST).write_text(datetime.now(UTC).isoformat())
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result.exists():
            text = result.read_text().strip()
            if text == "stopping":
                return True, "停止します。1分ほどで止まります"
            reason = text.removeprefix("busy:").strip() or text
            return False, f"今は停止できません（{reason}）"
        time.sleep(poll)
    return None, "停止を依頼しましたが、返事がありません。数分たっても止まらなければ、もう一度試してください"
