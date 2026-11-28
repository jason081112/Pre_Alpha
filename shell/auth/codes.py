# SPDX-FileCopyrightText: 2026 jason081112
# SPDX-License-Identifier: AGPL-3.0-or-later
"""邮箱验证码 / 密码重置码（#103）。

只存 SHA-256，不存明文；一个码只能成功用一次，失败累计次数。
和 auth.db 同一个文件，但独立连接，避免和 AuthStore 的锁互相等待。
"""

import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable

__all__ = ["CodeStore", "KINDS"]

KINDS = ("verify", "reset")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS auth_code (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    email       TEXT NOT NULL DEFAULT '',
    code_hash   TEXT NOT NULL,
    expires_at  REAL NOT NULL,
    attempts    INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL,
    consumed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_auth_code_user
    ON auth_code(user_id, kind, id);
"""


class CodeStore:
    """验证码存储。"""

    def __init__(self, path: str | Path, clock: Callable[[], float] = time.time):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def issue(
        self,
        user_id: str,
        kind: str,
        code_hash: str,
        *,
        email: str = "",
        ttl: float = 600.0,
    ) -> int:
        if kind not in KINDS:
            raise ValueError("unsupported code kind")
        if not user_id or not code_hash:
            raise ValueError("user_id and code_hash are required")
        now = float(self._clock())
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO auth_code"
                " (user_id, kind, email, code_hash, expires_at, attempts, created_at)"
                " VALUES (?, ?, ?, ?, ?, 0, ?)",
                (user_id, kind, email, code_hash, now + float(ttl), now),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def consume(
        self,
        user_id: str,
        kind: str,
        code_hash: str,
        *,
        max_attempts: int = 5,
    ) -> str:
        """用一次码，返回 ok / missing / expired / too_many / invalid。"""
        now = float(self._clock())
        with self._lock:
            row = self._conn.execute(
                "SELECT id, code_hash, expires_at, attempts FROM auth_code"
                " WHERE user_id = ? AND kind = ? AND consumed_at IS NULL"
                " ORDER BY id DESC LIMIT 1",
                (user_id, kind),
            ).fetchone()
            if row is None:
                return "missing"
            if int(row["attempts"]) >= max_attempts:
                return "too_many"
            if float(row["expires_at"]) <= now:
                return "expired"
            if not _same(row["code_hash"], code_hash):
                self._conn.execute(
                    "UPDATE auth_code SET attempts = attempts + 1 WHERE id = ?", (row["id"],)
                )
                self._conn.commit()
                return "invalid"
            self._conn.execute(
                "UPDATE auth_code SET consumed_at = ?, attempts = attempts + 1 WHERE id = ?",
                (now, row["id"]),
            )
            self._conn.commit()
            return "ok"

    def last_sent_at(self, user_id: str, kind: str) -> float | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT MAX(created_at) AS ts FROM auth_code WHERE user_id = ? AND kind = ?",
                (user_id, kind),
            ).fetchone()
        return float(row["ts"]) if row and row["ts"] is not None else None

    def count_since(self, user_id: str, kind: str, since: float) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM auth_code"
                " WHERE user_id = ? AND kind = ? AND created_at >= ?",
                (user_id, kind, float(since)),
            ).fetchone()
        return int(row["n"] if row else 0)

    def purge(self, older_than: float = 7 * 86400.0) -> int:
        cutoff = float(self._clock()) - float(older_than)
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM auth_code WHERE created_at < ?", (cutoff,)
            )
            self._conn.commit()
            return cur.rowcount or 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _same(a: str, b: str) -> bool:
    """定长比较，避免计时侧信道（值本来就是 sha256 十六进制）。"""
    import hmac

    return hmac.compare_digest(str(a), str(b))
