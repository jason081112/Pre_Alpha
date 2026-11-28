# Alpha

**一个真正能聊的陪伴型 AI —— 单人格小岚，长期记忆，BYOK。**

线上 beta：<https://47.239.51.212.sslip.io/> · [价格](https://jason081112.github.io/Pre_Alpha/pricing/) · [隐私](https://jason081112.github.io/Pre_Alpha/legal/privacy.html) · [条款](https://jason081112.github.io/Pre_Alpha/legal/terms.html) · [模型披露](https://jason081112.github.io/Pre_Alpha/legal/models.html)

[![frontend-smoke](https://github.com/jason081112/Pre_Alpha/actions/workflows/frontend-smoke.yml/badge.svg)](https://github.com/jason081112/Pre_Alpha/actions/workflows/frontend-smoke.yml)
[![phase](https://img.shields.io/badge/phase-public%20beta-2ea44f)](#路线图)
[![license](https://img.shields.io/badge/license-Apache--2.0%20%2B%20AGPL--3.0-3fb950)](LICENSING.md)

[项目主页](https://jason081112.github.io/Pre_Alpha/) · [开发看板](https://github.com/users/jason081112/projects/1) · [架构说明](docs/architecture.md) · [Open Core 边界](docs/open-core.md)

---

## 这是什么

Alpha 是一个 **隐私优先的 C 端陪伴 AI**，单人格（小岚）跑在 OpenHer 人格引擎上：性格不写进 prompt，而是从驱力代谢、风格记忆与长期记忆里长出来。

产品本身不蒸馏、不上传用户的原始聊天记录；人格是引擎里的一份状态，记忆按用户隔离存放，可导出、可注销删除。

## 现在能做什么

- **对话**：邮箱注册（验证码）→ 隐私同意 → 流式回复；多段气泡按节奏逐条出现，上滑不抢滚动条；长期记忆与人格状态按用户隔离。
- **账号与安全**：密码找回（邮件验证码）、落库限流（登录/注册/发码）、Token 轮换、账号注销（输入确认词 → 7 天冷静期可撤销 → 级联清除并出回执）。
- **模型**：平台默认路由（每日额度）或 BYOK（8 家 provider，Key 加密存储、可探活、可撤销）；`/v1/chat/completions` 流式/非流式兼容 OpenAI SDK，`/v1/models` 返回 `alpha` / `xiaolan`。
- **商业化**：新用户 30 轮试用，之后单档 BYOK 订阅 $9/月 或 $90/年（USD），支持促销码；Waffo 收款、回调幂等落库、回调丢失时按订单对账。
- **内容安全**：输入侧 Prompt Sift、输出侧规则护栏（自伤/未成年/暴力/依赖/冒充）、举报入口（邮件通知 + JSONL 审计）、封禁与额度清零。
- **运维**：Docker Compose（app + Caddy）、`/healthz` 与 `/readyz` 分开探活、阿里云 ACR 镜像与一键回滚、每日 SQLite 在线快照（保留 30 天）。

## 路线图

- Capacitor Android 壳：[#103](https://github.com/jason081112/Pre_Alpha/issues/103)
- 自助取消订阅 / 客户门户（当前邮件人工）
- 多角色与自助人格蒸馏（产品收敛期不做）
- provider 训练开关逐家核对与条款归档：[#77](https://github.com/jason081112/Pre_Alpha/issues/77)
- 英文版

## 架构

```text
客户端         Web / PWA（先做） · CLI · [APK / 微信桥 搁置]
                 │ HTTPS + WebSocket
接入层         认证 / 会话 / 限流 / 配额 / OpenAI 兼容端点
                 │
桥接层         profile2soul：文本人格 → SOUL.md / seeds / 记忆 / 驱力
                 │
引擎层         OpenHer：按需加载状态 → 跑一轮 → 持久化
数据层         会话状态 · 每用户记忆（SQLite FTS5 / 可选 EverOS） · 账号 / BYOK
```

部署形态是 **云端引擎 + 轻量 Web/PWA**：手机只跑浏览器客户端，Termux 仅作开发环境。上游 OpenHer 保持原样，本项目在外部加「接入层 + 桥接层 + 数据 / 账号层」，决策见 [ADR-0001](docs/adr/0001-deployment-cloud-web-first.md) 与 [ADR-0002](docs/adr/0002-shell-as-product-layer.md)。

## 快速开始

需要 Linux（容器 / VPS / Codespaces）与 Python 3.11+。Termux / Android 不支持直接安装依赖，原因见 [`docs/p1-04-env-setup.md`](docs/p1-04-env-setup.md)。

```bash
git clone git@github.com:jason081112/Pre_Alpha.git
cd Pre_Alpha

./setup.sh --fetch                 # 拉取 OpenHer，创建 venv，安装依赖
# 编辑 vendor/OpenHer/.env，填入至少一个 provider 的 key
source vendor/OpenHer/.venv/bin/activate

python3 -m shell.app               # 默认 0.0.0.0:8000
```

打开 `http://localhost:8000/`，用邮箱注册（`ALPHA_REQUIRE_INVITE=1` 时才需要邀请码，
`scripts/dev/make_invite.py` 可生成）。注册后需完成邮箱验证码才可聊天。

也可以直接用 Docker 起生产形态：

```bash
cp .env.example .env        # 至少填一个 provider key
./scripts/dev/docker_deploy.sh
```

开发期可设 `ALPHA_AUTH_DISABLED=1` 跳过登录（所有请求按 `local` 用户处理）。

### CLI

```bash
python3 -m cli.main persona list
python3 -m cli.main persona new --from scratch --id xiaolan --name 小岚
python3 -m cli.main persona preview xiaolan
python3 -m cli.main persona check xiaolan
python3 -m cli.main route set --provider ollama-cloud --model gemma4:31b
python3 -m cli.main profile2soul .data/profile --out .data/soul --write
```

### API

| 端点 | 说明 |
|---|---|
| `POST /api/auth/register` / `login` / `refresh` | 邮箱 + 密码（邀请码可选，默认关闭） |
| `POST /api/auth/verify/send` / `verify` | 邮箱验证码（未验证不能聊天） |
| `POST /api/auth/password/forgot` / `reset` | 密码找回（验证码，重置后全端下线） |
| `GET/POST /api/billing/status`·`checkout`·`sync` | 试用与订阅、Waffo 收款、回调丢失对账 |
| `GET/POST /api/me/delete`·`cancel` | 账号注销（冷静期可撤销） |
| `GET /v1/models` | 可用人格 / 模型列表 |
| `POST /v1/chat/completions` | OpenAI 兼容，支持流式 |
| `WS /ws/chat/stream` | Web 聊天页使用的真流式端点 |
| `/v1/personas` | 人格 CRUD、版本、软删除、fork |
| `/api/chat/history/{persona}` | 会话历史 |
| `/api/export/chat/{persona}` | 导出 Markdown / JSON |

契约见 [`docs/openapi-personas.yaml`](docs/openapi-personas.yaml)、[`docs/p1-68-openai-compat.md`](docs/p1-68-openai-compat.md)、[`docs/p4-83-personas-api.md`](docs/p4-83-personas-api.md)。

## 开发进度

已进入 **公开 beta**（2026-11-28）：核心链路上线并通过线上验收 —— 注册与邮箱验证、对话与记忆、
BYOK 与平台额度、30 轮试用与订阅、内容审核与举报、账号注销、容器化部署与每日备份。

| 阶段 | 内容 | 状态 |
|---|---|---|
| P0–P3 | 调研 / 后端 / 蒸馏 / 桥接 | 完成 |
| P4 | 交互层（Web/PWA、流式、节奏渲染、安全基线） | Web 完成；Android 壳见 #103 |
| P5 | 隐私合规（政策/同意/审核/注销/备份） | 完成；provider 训练开关待人工核对（#77） |
| P6 | 工程基建（容器化/健康检查/回滚） | 完成；打包与 CHANGELOG 待做 |

完整任务与状态以 [Project Alpha](https://github.com/users/jason081112/projects/1) 为准；
[项目主页](https://jason081112.github.io/Pre_Alpha/) 同步发布。

## 仓库结构

```text
Pre_Alpha/
├── shell/           # 接入层 + Web 聊天页 + 流式端点 + 人格 API
├── bridge/          # profile2soul / soul2profile 等映射
├── cli/             # alpha 命令行
├── tests/           # 零依赖测试 + 合成 golden
├── docs/            # 架构、ADR、各阶段实现与验收记录
├── site/            # 项目主页（GitHub Pages，静态、无构建）
├── scripts/dev/     # 环境恢复、验证、实验脚本
└── vendor/          # 上游 OpenHer / Distilly（不入库，按脚本拉取）
```

`vendor/` 不随仓库分发；`scripts/dev/fetch_openher.sh`、`fetch_distilly.sh` 固定版本拉取，保证可复现。

## 隐私与边界

本项目是 **open core**，不是全开源：

- **公开**：协议、客户端、CLI、单用户自托管、本地蒸馏、加密与导出工具
- **私有**：精修蒸馏、评测资产、托管控制面、审核风控、计费、托管记忆
- 原始聊天记录与 `.env` 不入库；`refine` 请求出现 `raw_text` / `messages` / `chat_log` 等键直接 422
- 云端模式承诺：传输加密、不训练、不分享、可导出可删除、首次启动明示（静态加密与密钥轮换不在 beta 范围）
- 蒸馏**他人**聊天记录前请取得当事人同意

细节：[`docs/open-core.md`](docs/open-core.md) · [`docs/refine-api.md`](docs/refine-api.md) · [`SECURITY.md`](SECURITY.md) · [`LICENSING.md`](LICENSING.md)

## 文档

- [架构说明](docs/architecture.md)
- [决策记录](docs/adr/)
- [P2 字段映射](docs/p2-30-field-mapping.md) / [P3 桥接](docs/p3-42-cli-profile2soul.md)
- [P4 Web 聊天页](docs/p4-46-web.md) / [流式 WS](docs/p4-94-stream.md) / [多段推送](docs/p4-96-segments.md)
- [部署与容器化](docs/docker.md) / [备份与恢复](docs/backup.md) / [订阅与计费](docs/billing.md)
- [人格体检](docs/p4-86-persona-check.md) / [人格 API](docs/p4-83-personas-api.md)

## 致谢

- [OpenHer](https://github.com/kellyvv/OpenHer)（Apache-2.0）— 人格引擎
- [Distilly](https://github.com/titanwings/distilly)（MIT）— 聊天记录蒸馏流程与六层人格
- [EverOS](https://github.com/EverMind-AI/EverOS)（Apache-2.0）— 可选长期记忆后端

完整版权与许可证见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。本项目代码以 [Apache-2.0](LICENSE) 为主；自托管服务端入口为 AGPL-3.0-or-later，文档为 CC BY 4.0，详见 [`LICENSING.md`](LICENSING.md)。
