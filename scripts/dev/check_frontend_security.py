#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 jason081112
# SPDX-License-Identifier: AGPL-3.0-or-later
"""#82 前端安全基线的静态检查。

零依赖，CI 和本地都能跑：

    python3 scripts/dev/check_frontend_security.py

检查的是「不会因为某次改动悄悄回退」的硬约束，不是替代浏览器里的
XSS / CSP 手工验证。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "shell" / "ui.py"
SW = ROOT / "site" / "static" / "sw.js"
CONSENT = ROOT / "shell" / "consent.py"
WS_STREAM = ROOT / "shell" / "ws_stream.py"
APP = ROOT / "shell" / "app.py"
STORE = ROOT / "shell" / "auth" / "store.py"
PRIVACY_PAGE = ROOT / "site" / "legal" / "privacy.html"

failures: list[str] = []
checks = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global checks
    checks += 1
    if ok:
        print(f"  [PASS] {name}")
    else:
        print(f"  [FAIL] {name}{' — ' + detail if detail else ''}")
        failures.append(name)


def main() -> int:
    ui = UI.read_text(encoding="utf-8")
    sw = SW.read_text(encoding="utf-8")

    # ── CSP ────────────────────────────────────────────────────
    print("CSP")
    check("禁止 unsafe-inline", "unsafe-inline" not in ui)
    check("禁止 unsafe-eval", "unsafe-eval" not in ui)
    check("启用 Trusted Types 强制", "require-trusted-types-for 'script'" in ui)
    check("Trusted Types 策略白名单", "trusted-types alpha-html alpha-sw" in ui)
    check("connect-src 只放自身", "connect-src 'self'" in ui)
    check("frame-ancestors none", "frame-ancestors 'none'" in ui)

    # ── 危险 DOM/脚本 API ─────────────────────────────────────
    print("DOM 注入面")
    check("无 eval(", not re.search(r"\beval\s*\(", ui))
    check("无 new Function(", "new Function(" not in ui)
    check("无 document.write", "document.write" not in ui)
    check("无 insertAdjacentHTML", "insertAdjacentHTML" not in ui)

    # innerHTML 只允许出现在 setHTML 封装内部（经 Trusted Types 策略）
    bad_inner = [
        (n, line.strip())
        for n, line in enumerate(ui.splitlines(), 1)
        if ".innerHTML" in line and "htmlPolicy" not in line and "等注入点" not in line
    ]
    check("innerHTML 只走 setHTML 封装", not bad_inner, str(bad_inner[:3]))

    # ── Key 不落前端存储 ─────────────────────────────────────
    print("Key 处理")
    storage_key = re.compile(
        r"(?:localStorage|sessionStorage)\.(?:setItem|getItem)\s*\([^)]*"
        r"(?:api_key|apiKey|provider_key|provKey)",
        re.IGNORECASE,
    )
    check("Key 不写 localStorage/sessionStorage", not storage_key.search(ui))
    check("Key 输入框 type=password", 'id="apiKey" type="password"' in ui)
    check("Key 输入框禁自动填充", 'id="apiKey"' in ui and "autocomplete=\"new-password\"" in ui)
    check("Key 不进 URL", "api_key=" not in ui or "api_key=***" in ui)
    check("提交后清空输入框", re.search(r'apiKey"\)\.value = ""', ui) is not None)
    check("错误信息脱敏函数存在", "function redact(" in ui and "Bearer ***" in ui)

    # ── Service Worker ───────────────────────────────────────
    print("Service Worker")
    check("SW 不缓存 API", "/api/" not in sw or "不缓存" in sw)
    check("SW 不缓存 WS", "/ws" not in sw or "不缓存" in sw)

    # ── 隐私同意（#76）───────────────────────────────────────
    print("隐私同意")
    consent_src = CONSENT.read_text(encoding="utf-8")
    page = PRIVACY_PAGE.read_text(encoding="utf-8")
    m_ver = re.search(r'PRIVACY_VERSION\s*=\s*"([^"]+)"', consent_src)
    m_page = re.search(r"版本\s*([0-9]+(?:\.[0-9]+)*)", page)
    check(
        "代码与隐私页版本号一致",
        bool(m_ver and m_page and m_ver.group(1) == m_page.group(1)),
        f"code={m_ver.group(1) if m_ver else '?'} page={m_page.group(1) if m_page else '?'}",
    )
    ws_src = WS_STREAM.read_text(encoding="utf-8")
    check("WS 接受 consent_check", "consent_check" in ws_src)
    check("WS 未同意时拒绝 chat", "consent_required" in ws_src)
    check("app 注入 has_consent", "has_consent" in APP.read_text(encoding="utf-8"))
    check("consent 表存在", "auth_consent" in STORE.read_text(encoding="utf-8"))
    check("前端有同意界面", 'id="consent"' in ui and 'id="consentAgree"' in ui)
    check("前端处理 consent_required", 'consent_required' in ui)

    # ── 账号注销（#75）───────────────────────────────────────
    print("账号注销")
    account = (ROOT / "shell" / "account.py").read_text(encoding="utf-8")
    check("account.py 不含 future import（否则 FastAPI 请求体变 query）",
          not re.search(r"^from __future__ import", account, re.M))
    check("有注销申请/撤销/管理执行端点",
          all(p in account for p in
              ("/api/me/delete", "/api/me/delete/cancel", "/api/admin/deletions/run")))
    check("管理执行要求 admin token",
          "x-alpha-admin-token" in account and "ALPHA_ADMIN_TOKEN" in account)
    check("确认字为「删除」且必须匹配", 'CONFIRM_WORD = "删除"' in account and "CONFIRM_WORD" in account)
    check("级联清除覆盖聊天/引擎/记忆",
          all(k in account for k in ("chat_messages", "chat_summary", "memories")))
    check("清理审计表", "account_purge_log" in account)
    check("app 挂载注销路由与到期任务",
          "build_account_router" in APP.read_text(encoding="utf-8")
          and "run_due" in APP.read_text(encoding="utf-8"))
    check("前端有注销入口与冷静期撤回",
          'id="deleteBtn"' in ui and 'id="deleteDialog"' in ui
          and 'id="delUndo"' in ui and "/api/me/delete" in ui)

    # ── 账号安全（#103）───────────────────────────────────────
    print("账号安全")
    auth_api = (ROOT / "shell" / "auth" / "api.py").read_text(encoding="utf-8")
    auth_svc = (ROOT / "shell" / "auth" / "service.py").read_text(encoding="utf-8")
    rate = (ROOT / "shell" / "ratelimit.py").read_text(encoding="utf-8")
    code_src = (ROOT / "shell" / "auth" / "codes.py").read_text(encoding="utf-8")
    app_src = APP.read_text(encoding="utf-8")
    openai_src = (ROOT / "shell" / "openai_api.py").read_text(encoding="utf-8")
    check("验证与找回端点齐全",
          all(p in auth_api for p in
              ('"/verify/send"', '"/verify"', '"/password/forgot"', '"/password/reset"')))
    check("登录/注册有落库限流",
          "limiter.hit" in rate and '"login:ip:"' in auth_api and '"reg:ip:"' in auth_api)
    check("限流状态在 SQLite 而非内存",
          "auth_throttle" in rate and "CREATE TABLE" in rate)
    check("X-Forwarded-For 仅在本机代理时采信",
          "127.0.0.1" in rate and "x-forwarded-for" in rate)
    check("验证码只存哈希", "hash_secret" in auth_svc and "code_hash" in code_src
          and "code_hash = ?" not in auth_api)
    check("验证码有过期与尝试次数上限",
          "expires_at" in code_src and "max_attempts" in code_src and "too_many" in code_src)
    check("重置密码吊销全部 token", "revoke_user_tokens" in auth_svc)
    check("找回接口不暴露邮箱是否存在",
          "request_reset_code" in auth_svc and '{"sent": True}' in auth_svc)
    check("app 把限流器注入 auth 路由", "limiter=rate_limiter" in app_src)
    check("聊天门槛先查邮箱验证",
          "is_verified" in app_src and "email_unverified" in app_src)
    check("WS 与 OpenAI 都返回 email_unverified",
          "email_unverified" in WS_STREAM.read_text(encoding="utf-8")
          and "email_unverified" in openai_src)
    check("前端有验证卡与忘记密码入口",
          'id="verifyDialog"' in ui and 'id="forgotDialog"' in ui
          and 'id="forgotOpen"' in ui and "email_unverified" in ui)
    check("备份脚本与定时器存在",
          (ROOT / "scripts" / "dev" / "backup_databases.py").is_file()
          and (ROOT / "deploy" / "prealpha-backup.timer").is_file()
          and (ROOT / "deploy" / "prealpha-backup.service").is_file())
    backup = (ROOT / "scripts" / "dev" / "backup_databases.py").read_text(encoding="utf-8")
    check("备份用 sqlite backup API 且可校验",
          ".backup(" in backup and "integrity_check" in backup and "sha256" in backup)

    print(f"\n{checks - len(failures)}/{checks} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
