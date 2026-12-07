"""control.request_stop のテスト。CPU機の代わりに、スレッドで目印を見て結果を書く。"""

import threading
import time

from vsl import control


def fake_host(d, answer, delay=0.1):
    def run():
        for _ in range(100):
            if (d / control.REQUEST).exists():
                time.sleep(delay)
                (d / control.REQUEST).unlink()
                (d / control.RESULT).write_text(answer + "\n")
                return
            time.sleep(0.02)

    t = threading.Thread(target=run)
    t.start()
    return t


def test_stopping(tmp_path):
    t = fake_host(tmp_path, "stopping")
    stopping, msg = control.request_stop(tmp_path, timeout=3, poll=0.02)
    t.join()
    assert stopping is True and "停止します" in msg


def test_busy_shows_reason(tmp_path):
    t = fake_host(tmp_path, "busy: GPU機が 1 台オンライン")
    stopping, msg = control.request_stop(tmp_path, timeout=3, poll=0.02)
    t.join()
    assert stopping is False and "GPU機が 1 台オンライン" in msg


def test_old_result_is_ignored(tmp_path):
    (tmp_path / control.RESULT).write_text("stopping")  # 前回の結果が残っていても使わない
    stopping, _ = control.request_stop(tmp_path, timeout=0.2, poll=0.02)
    assert stopping is None
    assert (tmp_path / control.REQUEST).exists()


def test_timeout(tmp_path):
    stopping, msg = control.request_stop(tmp_path, timeout=0.1, poll=0.02)
    assert stopping is None and "返事がありません" in msg
