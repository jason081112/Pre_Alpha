# 订阅与试用（#102）

单一 BYOK 档：$9 / 月，$90 / 年；新用户免费 30 轮（按 AI 回复条数计）。
国内支付（微信 / 支付宝只支持一次性付款）：30 天通行证 ¥60、365 天通行证 ¥600。
价格的唯一来源是 `shell/plans.py`，`site/pricing/index.html` 由
`scripts/dev/gen_pricing_page.py` 生成，CI 用 `--check` 防止手改漂移。

## 运行方式

| 项目 | 位置 |
| --- | --- |
| 试用轮数 / 订阅状态 | `$ALPHA_DATA_DIR/billing.db`（默认 `/var/lib/prealpha/billing.db`） |
| 用户侧接口 | `GET /api/billing/status`、`POST /api/billing/checkout` |
| Waffo 回调 | `POST /api/billing/webhook`（原始 body + `X-Waffo-Signature`） |
| 试用拦截 | WS 返回 `{"type":"error","code":"trial_exhausted"}`；`/v1` 返回 402 |

订阅有效状态：`active`、`canceling`、`past_due`（`past_due` 保留 7 天宽限）。
`canceled` 或 `refund.succeeded` 立即失去权益；试用轮数不因订阅而清零。

## 环境变量

| 变量 | 说明 |
| --- | --- |
| `WAFFO_MERCHANT_ID` | Waffo 商户号 |
| `WAFFO_STORE_ID` | 店铺 ID（`STO_...`） |
| `WAFFO_PRIVATE_KEY_B64` | base64 的 PKCS#8 私钥（签名用） |
| `WAFFO_WEBHOOK_PUBLIC_KEY_B64` | base64 的 Webhook 公钥（验签用） |
| `WAFFO_PRODUCT_BYOK_MONTHLY` | 月付商品 ID（`PROD_...`） |
| `WAFFO_PRODUCT_BYOK_YEARLY` | 年付商品 ID |
| `WAFFO_PRODUCT_PASS_30` | 30 天通行证商品 ID（CNY 60，一次性） |
| `WAFFO_PRODUCT_PASS_365` | 365 天通行证商品 ID（CNY 600，一次性） |
| `ALPHA_BILLING_MODE` | `test` / `prod`，仅用于展示与日志 |
| `ALPHA_PUBLIC_URL` | 支付成功回跳的站点根地址 |
| `ALPHA_BILLING_DB` | 可选，覆盖 billing.db 路径 |

密钥只在服务器 `/etc/prealpha/env`（600），不进仓库、不进日志。

## 国内支付：一次性通行证

微信 / 支付宝在 Waffo 上**不能订阅**（订阅订单不会出现在钱包收银台），所以另开两个一次性商品：

| 商品 | 价格 | 有效期 |
| --- | --- | --- |
| Alpha 30 天通行证 | ¥60 CNY | 30 天 |
| Alpha 365 天通行证 | ¥600 CNY | 365 天 |

- 商品 `metadata` 必须带 `{"pass_days": 30}` / `{"pass_days": 365}`；`order.completed`
  回调里没有 `productId`，服务端靠 `productMetadata.pass_days` 授权。
- 支付成功后从「今天」或「未到期的 current_period_end」顺延，`interval` 记为
  `pass30` / `pass365`，`source=pass`；重复投递按 eventId 幂等。
- 到期不会自动续费，UI 文案已写明「到期后手动续」。
- 微信单买家每自然月限额 ¥1,000；Alipay 单笔上限 ¥300,000。
- 费率：卡 / Apple Pay / Google Pay 3.9% + $0.50；微信 / 支付宝 3.9%，无固定费。

## 生产切换与优惠码

```bash
# 1) 商品发布（test key；单向 test→prod，ID 不变）
python3 scripts/dev/waffo_prod_setup.py status
python3 scripts/dev/waffo_prod_setup.py prepare --ids-out /root/waffo-ids.json

# 2) 生产 webhook + 优惠码（生产 key）
python3 scripts/dev/waffo_prod_setup.py activate \
  --ids /root/waffo-ids.json \
  --url https://47.239.51.212.sslip.io/api/billing/webhook \
  --code ALPHA93 --percent 93 --max-redemptions 15
```

- 生产 webhook 公钥没有 API，只能从 Dashboard → Settings → Webhooks → Production 复制，
  base64 后写入 `WAFFO_WEBHOOK_PUBLIC_KEY_B64`。
- `ALPHA93`：93% off，仅首期（`duration=once`），共 15 次，每人 1 次，覆盖 4 个商品。
  月付折后 $0.63（≈¥4.2），年付 $6.30（≈¥42）。卡通道月付实收 ≈$0.105；
  93% 已接近卡通道盈亏平衡（$0.53），不要再加大折扣。
- 优惠码按环境隔离，test 建的码不能在 live 用。

## 首次配置 / 换环境

```bash
# 在服务器上，用 venv（本机没有 cryptography）
ssh root@47.239.51.212
set -a; . /etc/prealpha/env; set +a
/opt/prealpha/vendor/OpenHer/.venv/bin/python /opt/prealpha/scripts/dev/waffo_setup.py
```

脚本会：列出商品 → 缺的按 `plans.py` 价格创建 → 发布到生产 →
注册 webhook（`ALPHA_PUBLIC_URL + /api/billing/webhook`）→ 打印商品 ID。
把打印出的 `WAFFO_PRODUCT_BYOK_MONTHLY/YEARLY` 写回 `/etc/prealpha/env` 后重启。

## 手工核对

```bash
# 商品与价格
curl -s https://47.239.51.212.sslip.io/api/billing/status   # 需登录 token

# 回调必须用原始 body 验签；测试卡：成功 4576 7500 0000 0110 / 拒付 ...0220
```

测试订单完成后，`billing.db` 的 `billing_subscription.status` 应为 `active`，
`billing_event` 里能看到 `subscription.activated` 等事件；重复投递只留一条。

## 回调丢失时的对账

`POST /api/billing/sync`：本地没有有效订阅时，用 `orderMerchantExternalId = user_id`
向 Waffo 查一次订阅（`subscriptionOrders`），查到 active/canceling/past_due 就写回
`billing.db`。支付成功回跳页（`/?billing=success`）每 1.5 秒调它，最多 20 次；
支付已完成但回调 401/超时也不会丢权益。

## 已知限制

- 自助取消/客户门户还没接入（`issue-session-token` + portal），目前走邮件人工取消。
- 订阅页只做单档；多档/升级降级未做。
- `past_due` 宽限 7 天，之后仍不恢复则视为无权益（`is_subscribed` 返回 False）。
