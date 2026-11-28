#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 jason081112
# SPDX-License-Identifier: AGPL-3.0-or-later
"""#103 数据库备份脚本的零依赖测试。

    python3 tests/test_backup.py
"""

import hashlib
import importlib.util
import os
import sqlite3
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location(
    "backup_databases", ROOT / "scripts" / "dev" / "backup_databases.py"
)
backup = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(backup)  # type: ignore[union-attr]

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def make_db(path: Path, rows: int = 3) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t (v) VALUES (?)", [(f"v{i}",) for i in range(rows)])
    conn.commit()
    conn.close()


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        data = root / "data"
        engine = root / "engine"
        out = root / "backups"
        data.mkdir()
        engine.mkdir()
        make_db(data / "auth.db", 5)
        make_db(data / "billing.db", 2)
        make_db(engine / "chat.db", 4)

        report = backup.run(str(data), str(engine), str(out), 30, verify=True)
        check("备份成功", report.get("ok") is True, str(report)[:160])
        archive = Path(report["archive"])
        check("生成 tar.gz", archive.is_file() and archive.suffix == ".gz")
        check("sha256 文件存在且匹配",
              (out / (archive.name + ".sha256")).is_file()
              and hashlib.sha256(archive.read_bytes()).hexdigest() == report["sha256"])
        with tarfile.open(archive, "r:gz") as tar:
            names = sorted(tar.getnames())
        check("数据目录与引擎目录都入包",
              names == ["auth.db", "billing.db", "engine-chat.db"], str(names))
        check("备份文件权限 600（含个人信息）",
              (archive.stat().st_mode & 0o777) == 0o600
              and ((out / (archive.name + ".sha256")).stat().st_mode & 0o777) == 0o600)
        check("校验通过", report["verify"]["ok"] is True, str(report["verify"]))
        check("校验了 3 个库", report["verify"]["checked"] == 3)

        # 解包出来的快照必须能查
        with tempfile.TemporaryDirectory() as tmp2:
            with tarfile.open(archive, "r:gz") as tar:
                tar.extractall(tmp2)
            conn = sqlite3.connect(str(Path(tmp2) / "auth.db"))
            n = conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
            conn.close()
        check("快照内容完整（行数一致）", n == 5, f"rows={n}")

        # 保留期：把包改成 40 天前，再备一次应删掉旧包
        old = time.time() - 40 * 86400
        os.utime(archive, (old, old))
        os.utime(out / (archive.name + ".sha256"), (old, old))
        report2 = backup.run(str(data), str(engine), str(out), 30, verify=False)
        check("超出保留期的旧包被清理",
              report2.get("pruned") == sorted([archive.name, archive.name + ".sha256"]),
              str(report2.get("pruned")))
        check("新包保留", Path(report2["archive"]).is_file())

        empty = root / "empty"
        empty.mkdir()
        report3 = backup.run(str(empty), str(empty), str(out), 30)
        check("没有数据库时明确失败", report3.get("ok") is False, str(report3))

        report4 = backup.run(str(data), str(engine), str(out), 0, verify=False)
        check("保留期 0 表示不清理", "pruned" not in report4)

    print(f"\n{PASS}/{PASS + FAIL} passed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
