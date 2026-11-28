#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 jason081112
# SPDX-License-Identifier: AGPL-3.0-or-later
"""SQLite 在线快照备份（#103）。

用 sqlite3 的 backup API 拿一致性快照（不锁库、不用停服务），
打成一个 tar.gz 并写 .sha256；超过保留期的包自动删除。

    python3 scripts/dev/backup_databases.py
    python3 scripts/dev/backup_databases.py --verify
    python3 scripts/dev/backup_databases.py --data-dir /var/lib/prealpha --keep-days 30

数据目录里的 *.db 全部备；引擎数据目录（.data）同样处理，存在才备。
"""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import time
from pathlib import Path

DEFAULT_DATA = "/var/lib/prealpha"
DEFAULT_ENGINE = "/opt/prealpha/vendor/OpenHer/.data"
DEFAULT_OUT = "/opt/prealpha/backups"


def _dbs(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.glob("*.db") if p.is_file())


def _snapshot(src: Path, dst: Path) -> None:
    """sqlite backup API：读一致性快照，不阻塞写入方。"""
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
    target = sqlite3.connect(str(dst))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(
    data_dir: str,
    engine_dir: str,
    out_dir: str,
    keep_days: int,
    verify: bool = False,
) -> dict:
    data = Path(data_dir)
    engine = Path(engine_dir)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    sources = [(p, "data") for p in _dbs(data)] + [(p, "engine") for p in _dbs(engine)]
    if not sources:
        return {"ok": False, "error": "no databases found", "data_dir": str(data)}

    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    archive = out / f"db-{stamp}.tar.gz"
    n = 1
    while archive.exists():  # 同一秒内多次运行不能互相覆盖
        archive = out / f"db-{stamp}-{n}.tar.gz"
        n += 1
    copied: list[str] = []

    with tempfile.TemporaryDirectory(prefix="alpha-backup-") as tmp:
        stage = Path(tmp)
        with tarfile.open(archive, "w:gz") as tar:
            for src, kind in sources:
                # 同名冲突（两边都有 chat.db）时加前缀区分
                name = src.name if kind == "data" else f"engine-{src.name}"
                dst = stage / name
                _snapshot(src, dst)
                tar.add(dst, arcname=name)
                copied.append(name)
        digest = _sha256(archive)
        sha_file = out / (archive.name + ".sha256")
        sha_file.write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
        # 备份含个人信息：只给属主读
        for path in (archive, sha_file):
            try:
                path.chmod(0o600)
            except OSError:
                pass

    report: dict = {
        "ok": True,
        "archive": str(archive),
        "sha256": digest,
        "files": copied,
        "size_bytes": archive.stat().st_size,
    }

    if verify:
        report["verify"] = _verify(archive)

    removed = _prune(out, keep_days)
    if removed:
        report["pruned"] = removed
    return report


def _verify(archive: Path) -> dict:
    """解包到临时目录，对每个 db 跑 integrity_check。"""
    bad: list[str] = []
    checked = 0
    with tempfile.TemporaryDirectory(prefix="alpha-verify-") as tmp:
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(tmp)
        for db in sorted(Path(tmp).glob("*.db")):
            checked += 1
            try:
                conn = sqlite3.connect(str(db))
                row = conn.execute("PRAGMA integrity_check").fetchone()
                conn.close()
                if not row or str(row[0]).lower() != "ok":
                    bad.append(f"{db.name}: {row[0] if row else 'no result'}")
            except sqlite3.Error as exc:
                bad.append(f"{db.name}: {exc}")
    return {"ok": not bad, "checked": checked, "problems": bad}


def _prune(out: Path, keep_days: int) -> list[str]:
    """删掉超过保留期的包（按 mtime）。"""
    if keep_days <= 0:
        return []
    cutoff = time.time() - keep_days * 86400
    removed: list[str] = []
    for path in sorted(out.glob("db-*.tar.gz*")):
        try:
            if path.stat().st_mtime >= cutoff:
                continue
            path.unlink()
            removed.append(path.name)
        except OSError:
            continue
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SQLite 在线快照备份")
    parser.add_argument("--data-dir", default=os.getenv("ALPHA_DATA_DIR", DEFAULT_DATA))
    parser.add_argument("--engine-dir", default=os.getenv("ALPHA_ENGINE_DIR", DEFAULT_ENGINE))
    parser.add_argument("--out", default=os.getenv("ALPHA_BACKUP_DIR", DEFAULT_OUT))
    parser.add_argument("--keep-days", type=int, default=int(os.getenv("ALPHA_BACKUP_RETENTION_DAYS", "30")))
    parser.add_argument("--verify", action="store_true", help="备份后解包跑 integrity_check")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    report = run(args.data_dir, args.engine_dir, args.out, args.keep_days, args.verify)
    if not args.quiet:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("ok"):
        return 1
    if args.verify and not report.get("verify", {}).get("ok", True):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
