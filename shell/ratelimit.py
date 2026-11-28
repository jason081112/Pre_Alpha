# SPDX-FileCopyrightText: 2026 jason081112
# SPDX-License-Identifier: AGPL-3.0-or-later
"""固定窗口限流（#103）。

存在 SQLite 而不是内存：容器每次发版都会重启，内存计数等于每次给爆破的人
开一个新窗口。表很小，过期行定期清掉即可。

用法：

    limiter = RateLimiter("/var/lib/prealpha/auth.db")
    ok, retry_after = limiter.hit("login:ip:1.2.3.4", limit=10, window=900)
    if not ok:
        raise HTTPException(429, "尝试次数过多，请稍后再试", headers={"Retry-After": str(retry_after)})
"""

import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable

__all__ = ["RateLimiter", "client_ip"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS auth_throttle (
    key          TEXT PRIMARY KEY,
    window_start REAL NOT NULL,
    count        INTEGER NOT NULL DEFAULT 0
);
"""


class RateLimiter:
    """按 key 计数的固定窗口限流器。线程安全，单连接。"""

    def __init__(self, path: str | Path, clock: Callable[[], float] = time.time):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def hit(self, key: str, *, limit: int, window: float) -> tuple[bool, int]:
        """记一次尝试；返回 (是否放行, 建议的 Retry-After 秒数)。"""
        if not key or limit <= 0 or window <= 0:
            return True, 0
        now = float(self._clock())
        with self._lock:
            row = self._conn.execute(
                "SELECT window_start, count FROM auth_throttle WHERE key = ?", (key,)
            ).fetchone()
            if row is None or now - float(row[0]) >= window:
                self._conn.execute(
                    "INSERT INTO auth_throttle (key, window_start, count)"
                    " VALUES (?, ?, 1)"
                    " ON CONFLICT(key) DO UPDATE SET window_start = excluded.window_start,"
                    " count = 1",
                    (key, now),
                )
                self._conn.commit()
                return True, 0
            if int(row[1]) >= limit:
                retry = int(math.ceil(float(row[0]) + window - now))
                return False, max(1, retry)
            self._conn.execute(
                "UPDATE auth_throttle SET count = count + 1 WHERE key = ?", (key,)
            )
            self._conn.commit()
            return True, 0

    def reset(self, key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM auth_throttle WHERE key = ?", (key,))
            self._conn.commit()

    def purge(self, older_than: float = 86400.0) -> int:
        """删掉很久没动过的窗口，避免表无限长。"""
        cutoff = float(self._clock()) - float(older_than)
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM auth_throttle WHERE window_start < ?", (cutoff,)
            )
            self._conn.commit()
            return cur.rowcount or 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def client_ip(request, *, trust_forwarded: bool = True) -> str:
    """取客户端 IP。

    Caddy 反代后 request.client.host 永远是 127.0.0.1，必须看 X-Forwarded-For；
    只在本机代理时才信这个头，避免外部伪造。
    """
    peer = ""
    try:
        peer = (getattr(request.client, "host", "") or "").strip()
    except Exception:  # noqa: BLE001
        peer = ""
    if trust_forwarded and peer in {"127.0.0.1", "::1", "localhost"}:
        raw = ""
        try:
            raw = (request.headers.get("x-forwarded-for") or "").strip()
        except Exception:  # noqa: BLE001
            raw = ""
        if raw:
            first = raw.split(",")[0].strip()
            if first:
                return first
    return peer or "unknown"
