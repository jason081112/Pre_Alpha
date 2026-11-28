#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 jason081112
# SPDX-License-Identifier: AGPL-3.0-or-later
"""#103 限流 / 验证码 / 邮箱验证 / 密码找回 的零依赖测试。

    python3 tests/test_auth_codes.py
"""

import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shell.auth.codes import CodeStore  # noqa: E402
from shell.auth.service import AuthError, AuthService  # noqa: E402
from shell.auth.store import AuthStore, hash_secret  # noqa: E402
from shell.ratelimit import RateLimiter, client_ip  # noqa: E402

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


class Clock:
    def __init__(self) -> None:
        self.now = 1_700_000_000.0

    def __call__(self) -> float:
        return self.now

    def tick(self, seconds: float) -> None:
        self.now += seconds


class FakeRequest:
    def __init__(self, peer: str = "127.0.0.1", xff: str = "") -> None:
        self.client = type("C", (), {"host": peer})()
        self.headers = {"x-forwarded-for": xff} if xff else {}


def extract_code(body: str) -> str:
    hit = re.search(r"验证码：(\d{6})", body)
    return hit.group(1) if hit else ""


def main() -> int:
    print("RateLimiter")
    clock = Clock()
    limiter = RateLimiter(":memory:", clock=clock)
    allowed = [limiter.hit("k", limit=3, window=60)[0] for _ in range(4)]
    check("前 3 次放行、第 4 次拦截", allowed == [True, True, True, False], str(allowed))
    ok, retry = limiter.hit("k", limit=3, window=60)
    check("拦截时给出 Retry-After 秒数", not ok and 55 <= retry <= 60, f"retry={retry}")
    clock.tick(61)
    check("窗口过期后重新放行", limiter.hit("k", limit=3, window=60)[0])
    limiter.hit("other", limit=1, window=60)
    limiter.hit("other", limit=1, window=60)
    check("不同 key 互不影响", limiter.hit("k", limit=3, window=60)[0])
    clock.tick(7200)
    removed = limiter.purge(3600)
    check("purge 清理陈旧窗口", removed >= 1, f"removed={removed}")
    check("空 key 不拦截", limiter.hit("", limit=1, window=60)[0])

    print("client_ip")
    check("本机反代取 XFF 首跳", client_ip(FakeRequest("127.0.0.1", "1.2.3.4, 10.0.0.1")) == "1.2.3.4")
    check("非本机对端不信 XFF", client_ip(FakeRequest("9.9.9.9", "1.2.3.4")) == "9.9.9.9")
    check("无 XFF 回落对端地址", client_ip(FakeRequest("127.0.0.1")) == "127.0.0.1")

    print("CodeStore")
    cstore = CodeStore(":memory:", clock=clock)
    cstore.issue("u1", "verify", hash_secret("123456"), ttl=600)
    check("正确码可用", cstore.consume("u1", "verify", hash_secret("123456")) == "ok")
    check("同一码不能再用", cstore.consume("u1", "verify", hash_secret("123456")) == "missing")
    cstore.issue("u1", "verify", hash_secret("222222"), ttl=600)
    check("错码返回 invalid", cstore.consume("u1", "verify", hash_secret("000000")) == "invalid")
    for _ in range(4):
        cstore.consume("u1", "verify", hash_secret("000000"))
    check("累计 5 次后返回 too_many", cstore.consume("u1", "verify", hash_secret("222222")) == "too_many")
    cstore.issue("u2", "reset", hash_secret("333333"), ttl=5)
    clock.tick(6)
    check("过期码返回 expired", cstore.consume("u2", "reset", hash_secret("333333")) == "expired")
    check("没有码时返回 missing", cstore.consume("nobody", "verify", hash_secret("1")) == "missing")
    cstore.issue("u3", "verify", hash_secret("444444"))
    clock.tick(5)
    cstore.issue("u3", "verify", hash_secret("555555"))
    check("last_sent_at 取最新一条", abs((cstore.last_sent_at("u3", "verify") or 0) - clock.now) < 1)
    check("count_since 统计窗口内条数", cstore.count_since("u3", "verify", clock.now - 60) == 2)
    clock.tick(8 * 86400)
    check("purge 删除旧码", cstore.purge() >= 1)

    print("AuthService：注册即验证码")
    clock = Clock()
    store = AuthStore(":memory:")
    codes = CodeStore(":memory:", clock=clock)
    mails: list[tuple[str, str, str]] = []
    svc = AuthService(
        store,
        require_invite=False,
        clock=clock,
        codes=codes,
        mailer=lambda to, subject, body: mails.append((to, subject, body)),
    )
    bundle = svc.register("new@example.com", "password123")
    uid = bundle.user.id
    check("注册成功", bool(bundle.access_token))
    check("注册后自动发一封验证码", len(mails) == 1 and "验证码" in mails[0][2])
    check("注册后 email_verified=false", bundle.user.as_public()["email_verified"] is False)
    check("is_verified 初始为 False", svc.is_verified(uid) is False)
    check("local 开发模式视为已验证", svc.is_verified("local") is True)
    check("无邮箱用户视为已验证", svc.is_verified("") is True)

    code = extract_code(mails[-1][2])
    check("邮件里是 6 位数字", bool(re.fullmatch(r"\d{6}", code)))
    try:
        svc.confirm_verify(uid, "000000")
        check("错误验证码被拒", False)
    except AuthError as exc:
        check("错误验证码被拒", exc.code == "code_invalid" and exc.status_code == 422)
    public = svc.confirm_verify(uid, code)
    check("正确验证码通过", public["email_verified"] is True)
    check("is_verified 变为 True", svc.is_verified(uid) is True)

    print("AuthService：重发冷却与每日上限")
    try:
        svc.request_verify_code(uid)
        check("60 秒内重发被拒", False)
    except AuthError as exc:
        check("60 秒内重发被拒", exc.code == "code_cooldown" and exc.status_code == 429,
              f"{exc.code}/{exc.status_code}")

    clock.tick(61)
    for _ in range(4):
        svc.request_verify_code(uid)
        clock.tick(61)
    try:
        svc.request_verify_code(uid)
        check("每日 5 条上限生效", False)
    except AuthError as exc:
        check("每日 5 条上限生效", exc.code == "code_limit", exc.code)

    print("AuthService：密码找回")
    clock.tick(86400)
    before = len(mails)
    svc.request_reset_code("new@example.com")
    check("已注册邮箱收到重置码", len(mails) == before + 1)
    reset_code = extract_code(mails[-1][2])
    mail_unknown = svc.request_reset_code("nobody@example.com")
    check("未注册邮箱也返回 sent（不暴露存在）", mail_unknown == {"sent": True} and len(mails) == before + 1)

    try:
        svc.reset_password("new@example.com", "000000", "anotherpass1")
        check("错误重置码被拒", False)
    except AuthError as exc:
        check("错误重置码被拒", exc.code == "code_invalid")

    old_refresh = bundle.refresh_token
    svc.reset_password("new@example.com", reset_code, "anotherpass1")
    check("重置后旧密码失效", _raises(lambda: svc.login("new@example.com", "password123")))
    check("重置后新密码可登录", bool(svc.login("new@example.com", "anotherpass1")))
    check("重置后旧 token 被吊销", _raises(lambda: svc.refresh(old_refresh)))
    check("重置不影响已验证状态", svc.is_verified(uid) is True)

    print(f"\n{PASS}/{PASS + FAIL} passed")
    return 0 if FAIL == 0 else 1


def _raises(fn) -> bool:
    try:
        fn()
    except AuthError:
        return True
    return False


if __name__ == "__main__":
    raise SystemExit(main())
