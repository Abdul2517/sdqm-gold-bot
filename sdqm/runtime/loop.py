from __future__ import annotations

import time
from typing import Callable


def run_forever(service, interval: float = 5.0, should_stop: Callable[[], bool] = lambda: False,
                sleep: Callable[[float], None] = time.sleep, error_wait: float = 15.0) -> None:
    """Runs service.cycle() until stopped. An error in one cycle is recorded and never ends the loop."""
    while not should_stop():
        try:
            service.cycle()
        except KeyboardInterrupt:
            raise
        except Exception as exc:  # keep running; the error is on the record
            service.record_error("runtime", f"{type(exc).__name__}: {exc}")
            sleep(error_wait)
        sleep(interval)
