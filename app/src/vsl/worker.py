"""ワーカー（thumbnailer・indexer）の共通処理。"""

from __future__ import annotations

import logging
import signal
import time
from collections.abc import Callable


class Stopper:
    """SIGTERM・SIGINT を受けたら、処理中の1件（1バッチ）を終えてから止まる。"""

    def __init__(self) -> None:
        self.stopped = False
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)

    def _stop(self, *_: object) -> None:
        self.stopped = True

    def sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while not self.stopped and time.monotonic() < end:
            time.sleep(min(0.5, end - time.monotonic()))


def setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # リクエストのURLを毎回出さない


def run_loop(step: Callable[[], int], stopper: Stopper, idle_sleep: float, exit_when_empty: bool) -> None:
    """step() が処理した件数を返す。0 件のときは待つ（exit_when_empty なら終了する）。"""
    while not stopper.stopped:
        n = step()
        if n == 0:
            if exit_when_empty:
                return
            stopper.sleep(idle_sleep)
