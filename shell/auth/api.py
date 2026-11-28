# SPDX-FileCopyrightText: 2026 jason081112
# SPDX-License-Identifier: AGPL-3.0-or-later
"""认证 HTTP API。"""

from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

from .service import AuthError, AuthService

try:  # 让零依赖测试也能导入本模块的结构部分
    from ..ratelimit import client_ip
except Exception:  # pragma: no cover - 仅在缺少父包上下文时
    client_ip = None  # type: ignore[assignment]


class RegisterIn(BaseModel):
    email: str
    password: str
    invite_code: str | None = None


class LoginIn(BaseModel):
    email: str
    password: str


class RefreshIn(BaseModel):
    refresh_token: str


class LogoutIn(BaseModel):
    refresh_token: str | None = None


class VerifyIn(BaseModel):
    code: str


class ForgotIn(BaseModel):
    email: str


class ResetIn(BaseModel):
    email: str
    code: str
    password: str


def _raise(exc: AuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail=str(exc),
        headers={"X-Alpha-Error": exc.code},
    )


def _bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip() or None
    return None


def build_auth_router(service: AuthService, *, limiter=None) -> APIRouter:
    router = APIRouter(prefix="/api/auth", tags=["auth"])

    def _ip(request) -> str:
        if client_ip is None:
            return "unknown"
        return client_ip(request)

    def _limit(request, key: str, limit: int, window: float, message: str) -> None:
        """超限就抛 429；limiter 未配置时不动（测试/开发）。"""
        if limiter is None or not key:
            return
        ok, retry = limiter.hit(key, limit=limit, window=window)
        if not ok:
            raise HTTPException(
                429,
                message,
                headers={"Retry-After": str(retry), "X-Alpha-Error": "rate_limited"},
            )

    def _user_from(authorization: str | None):
        user = service.authenticate(_bearer(authorization))
        if user is None:
            raise HTTPException(
                401,
                "未登录",
                headers={"X-Alpha-Error": "unauthorized"},
            )
        return user

    @router.get("/config")
    def config() -> dict:
        return {
            "invite_required": service.require_invite,
            "methods": ["email_password"],
            "phone_login": False,
        }

    @router.post("/register", status_code=201)
    def register(payload: RegisterIn, request: Request) -> dict:
        _limit(request, "reg:ip:" + _ip(request), 5, 3600,
               "注册过于频繁，请稍后再试")
        try:
            return service.register(
                payload.email,
                payload.password,
                payload.invite_code,
            ).as_dict()
        except AuthError as exc:
            _raise(exc)

    @router.post("/login")
    def login(payload: LoginIn, request: Request) -> dict:
        ip = _ip(request)
        email = (payload.email or "").strip().lower()
        _limit(request, "login:ip:" + ip, 10, 900, "尝试次数过多，请稍后再试")
        _limit(request, "login:email:" + email, 5, 900, "该账号尝试次数过多，请稍后再试")
        try:
            return service.login(payload.email, payload.password).as_dict()
        except AuthError as exc:
            _raise(exc)

    # ── #103 邮箱验证 ────────────────────────────────────
    @router.post("/verify/send")
    def verify_send(request: Request, authorization: str | None = Header(default=None)) -> dict:
        user = _user_from(authorization)
        _limit(request, "vcode:ip:" + _ip(request), 10, 3600,
               "发送次数过多，请稍后再试")
        try:
            return service.request_verify_code(user.id)
        except AuthError as exc:
            _raise(exc)

    @router.post("/verify")
    def verify(
        payload: VerifyIn,
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> dict:
        user = _user_from(authorization)
        _limit(request, "vcheck:ip:" + _ip(request), 20, 900,
               "校验次数过多，请稍后再试")
        try:
            return {"user": service.confirm_verify(user.id, payload.code)}
        except AuthError as exc:
            _raise(exc)

    # ── #103 密码找回 ────────────────────────────────────
    @router.post("/password/forgot")
    def password_forgot(payload: ForgotIn, request: Request) -> dict:
        ip = _ip(request)
        email = (payload.email or "").strip().lower()
        _limit(request, "forgot:ip:" + ip, 10, 3600, "发送次数过多，请稍后再试")
        _limit(request, "forgot:email:" + email, 3, 3600, "发送次数过多，请稍后再试")
        return service.request_reset_code(payload.email)

    @router.post("/password/reset")
    def password_reset(payload: ResetIn, request: Request) -> dict:
        _limit(request, "reset:ip:" + _ip(request), 10, 900,
               "尝试次数过多，请稍后再试")
        try:
            service.reset_password(payload.email, payload.code, payload.password)
        except AuthError as exc:
            _raise(exc)
        return {"ok": True, "relogin": True}

    @router.post("/refresh")
    def refresh(payload: RefreshIn) -> dict:
        try:
            return service.refresh(payload.refresh_token).as_dict()
        except AuthError as exc:
            _raise(exc)

    @router.post("/logout")
    def logout(
        payload: LogoutIn | None = None,
        authorization: str | None = Header(default=None),
    ) -> dict:
        access = _bearer(authorization)
        refresh_token = payload.refresh_token if payload else None
        service.logout(access_token=access, refresh_token=refresh_token)
        return {"ok": True}

    @router.get("/me")
    def me(request: Request) -> dict:
        user_id = getattr(request.state, "user_id", None)
        user = service.get_user(user_id) if user_id else None
        if user is None:
            raise HTTPException(
                status_code=401,
                detail="未登录",
                headers={"X-Alpha-Error": "unauthorized"},
            )
        return {"user": user.as_public()}

    return router
