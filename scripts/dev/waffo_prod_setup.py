#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 jason081112
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Waffo 生产切换：通行证商品、发布、webhook、93% 优惠码。

凭据只从环境变量读，不落盘：

    # 1) test key：建两个 CNY 通行证 + 把 4 个商品发布到生产
    WAFFO_PRIVATE_KEY_B64=... python3 scripts/dev/waffo_prod_setup.py \
        prepare --ids-out /root/waffo-ids.json

    # 2) 生产 key：注册生产 webhook + 建 ALPHA93
    WAFFO_PRIVATE_KEY_B64=... python3 scripts/dev/waffo_prod_setup.py \
        activate --ids /root/waffo-ids.json --url https://<域名>/api/billing/webhook

    # 随时查
    WAFFO_PRIVATE_KEY_B64=... python3 scripts/dev/waffo_prod_setup.py status

环境里还需要 WAFFO_MERCHANT_ID / WAFFO_STORE_ID；商品 ID 默认读
WAFFO_PRODUCT_BYOK_MONTHLY / _YEARLY / WAFFO_PRODUCT_PASS_30 / _365。
"""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from shell.waffo import WEBHOOK_EVENTS, WaffoClient, WaffoError, from_env  # noqa: E402

PASS_DEFS = (
    ("pass30", "Alpha 30 天通行证", "60.00", {"pass_days": "30"}),
    ("pass365", "Alpha 365 天通行证", "600.00", {"pass_days": "365"}),
)
SUB_KEYS = (("monthly", "WAFFO_PRODUCT_BYOK_MONTHLY"), ("yearly", "WAFFO_PRODUCT_BYOK_YEARLY"))


def client() -> WaffoClient:
    c = from_env()
    if c is None:
        raise SystemExit("缺少 WAFFO_MERCHANT_ID / WAFFO_STORE_ID / WAFFO_PRIVATE_KEY_B64")
    return c


def _prod_id(obj) -> str:
    """从 create-product 的返回里找第一个 PROD_ 开头的 id。"""
    if isinstance(obj, str):
        return obj if obj.startswith("PROD_") else ""
    if isinstance(obj, dict):
        for value in obj.values():
            found = _prod_id(value)
            if found:
                return found
    if isinstance(obj, list):
        for item in obj:
            found = _prod_id(item)
            if found:
                return found
    return ""


def _is_dup(exc: WaffoError) -> bool:
    text = f"{exc} {exc.body}".lower()
    return any(k in text for k in ("already", "exist", "duplicate"))


def cmd_status(_args) -> int:
    c = client()
    subs = c.list_products()
    passes = c.list_onetime_products()
    hooks = c.list_webhooks()
    print(json.dumps(
        {
            "subscription_products": [
                {"id": p.get("id"), "name": p.get("name"), "status": p.get("status"),
                 "period": p.get("billingPeriod"), "prices": p.get("prices")}
                for p in subs
            ],
            "onetime_products": [
                {"id": p.get("id"), "name": p.get("name"), "status": p.get("status"),
                 "prices": p.get("prices")}
                for p in passes
            ],
            "webhooks": [
                {"id": h.get("id"), "url": h.get("url"), "testMode": h.get("testMode"),
                 "events": len(h.get("events") or [])}
                for h in hooks
            ],
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0


def cmd_prepare(args) -> int:
    c = client()
    existing = {str(p.get("name")): p for p in c.list_onetime_products()}
    ids = {}
    for key, name, amount, meta in PASS_DEFS:
        row = existing.get(name)
        if row:
            ids[key] = row.get("id")
            print(f"[skip] {name} 已存在 {ids[key]}")
        else:
            resp = c.create_onetime_product(name, amount, currency="CNY", metadata=meta)
            pid = _prod_id(resp)
            if not pid:
                print(f"[fail] {name} 创建返回没有 PROD_ id：{resp}")
                return 1
            ids[key] = pid
            print(f"[new ] {name} -> {pid} (CNY {amount})")

    for key, env_name in SUB_KEYS:
        pid = (os.environ.get(env_name) or "").strip()
        if not pid:
            print(f"[fail] 缺少 {env_name}")
            return 1
        ids[key] = pid

    for key in ("monthly", "yearly", "pass30", "pass365"):
        pid = ids[key]
        try:
            if key.startswith("pass"):
                c.publish_onetime_product(pid)
            else:
                c.publish_product(pid)
            print(f"[pub ] {key} {pid}")
        except WaffoError as exc:
            if _is_dup(exc):
                print(f"[skip] {key} {pid} 已发布过")
            else:
                print(f"[fail] {key} {pid} 发布失败：{exc} {exc.body[:200]}")
                return 1

    out = Path(args.ids_out).expanduser()
    out.write_text(json.dumps(ids, indent=2) + "\n")
    out.chmod(0o600)
    print(f"[ids ] {out}")
    return 0


def cmd_activate(args) -> int:
    c = client()
    ids = json.loads(Path(args.ids).expanduser().read_text())
    for key, env_name in SUB_KEYS:
        ids.setdefault(key, (os.environ.get(env_name) or "").strip())

    url = args.url.rstrip("/")
    hooks = c.list_webhooks()
    live = [h for h in hooks if str(h.get("url")) == url and not h.get("testMode")]
    if live:
        print(f"[skip] webhook 已存在 {live[0].get('id')}")
    else:
        resp = c.add_webhook(url, events=list(WEBHOOK_EVENTS), test_mode=False)
        print(f"[hook] {json.dumps(resp, ensure_ascii=False)[:200]}")

    product_ids = [ids[k] for k in ("monthly", "yearly", "pass30", "pass365") if ids.get(k)]
    try:
        resp = c.create_coupon(
            name=f"Alpha {args.percent}% 特惠",
            promotion_code=args.code,
            percent_off=args.percent,
            product_ids=product_ids,
            max_redemptions=args.max_redemptions,
            per_customer=1,
            duration="once",
        )
        print(f"[coupon] {json.dumps(resp, ensure_ascii=False)[:300]}")
    except WaffoError as exc:
        if _is_dup(exc):
            print(f"[skip] 优惠码 {args.code} 已存在")
        else:
            print(f"[fail] 建码失败：{exc} {exc.body[:300]}")
            return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Waffo 生产切换")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="列出商品/通行证/webhook").set_defaults(func=cmd_status)

    p = sub.add_parser("prepare", help="test key：建通行证并发布 4 个商品")
    p.add_argument("--ids-out", default="/root/waffo-ids.json")
    p.set_defaults(func=cmd_prepare)

    a = sub.add_parser("activate", help="生产 key：注册 webhook + 建优惠码")
    a.add_argument("--ids", default="/root/waffo-ids.json")
    a.add_argument("--url", default="https://47.239.51.212.sslip.io/api/billing/webhook")
    a.add_argument("--code", default="ALPHA93")
    a.add_argument("--percent", type=int, default=93)
    a.add_argument("--max-redemptions", type=int, default=15)
    a.set_defaults(func=cmd_activate)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
