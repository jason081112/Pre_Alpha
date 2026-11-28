# 数据库备份与恢复

SQLite 单机能扛住当前量级，但没有备份就没有退路。这里是 `#103` 落地的备份方案：**在线快照、每日一次、保留 30 天、可自检**。

## 备份什么

| 位置 | 内容 |
|---|---|
| `/var/lib/prealpha/*.db` | auth / limits / routing / billing / moderation / account / agent_extra |
| `/opt/prealpha/vendor/OpenHer/.data/*.db` | chat / openher / memory（对话与长期记忆） |

用 `sqlite3` 的 **backup API** 取一致性快照：备份期间不锁库、不用停服务，WAL 里的内容也会被带上。

产物：

```
/opt/prealpha/backups/db-YYYYMMDD-HHMMSS.tar.gz
/opt/prealpha/backups/db-YYYYMMDD-HHMMSS.tar.gz.sha256
```

同名冲突（两个目录都有 `chat.db`）时引擎侧文件入包改名为 `engine-chat.db`。

## 自动执行

宿主 systemd 定时器，每天 **04:10 UTC**（`Persistent=true`，关机错过会补跑）：

```bash
sudo cp deploy/prealpha-backup.service deploy/prealpha-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now prealpha-backup.timer
systemctl list-timers prealpha-backup.timer
journalctl -u prealpha-backup.service -n 20
```

定时器以 `alpha` 用户跑，`--verify` 会顺带解包跑 `PRAGMA integrity_check`。

## 手工执行

```bash
cd /opt/prealpha
sudo -u alpha env ALPHA_DATA_DIR=/var/lib/prealpha \
  ALPHA_ENGINE_DIR=/opt/prealpha/vendor/OpenHer/.data \
  ALPHA_BACKUP_DIR=/opt/prealpha/backups \
  python3 scripts/dev/backup_databases.py --verify
```

输出 JSON：包路径、sha256、入包文件、大小、校验结果；超过保留期的包在 `pruned` 里列出。

保留天数由 `--keep-days` / `ALPHA_BACKUP_RETENTION_DAYS` 控制，默认 30。`0` 表示不清理。

## 恢复

**先停写，再恢复**，否则恢复出来的库会被运行中的进程继续改写。

```bash
# 1. 停应用（保留反代，恢复后再起）
cd /opt/prealpha && docker compose stop app

# 2. 校验包完整性
cd backups && sha256sum -c db-20261128-041000.tar.gz.sha256
mkdir -p /tmp/restore && tar xzf db-20261128-041000.tar.gz -C /tmp/restore
sqlite3 /tmp/restore/auth.db 'PRAGMA integrity_check;'

# 3. 先留一份现状，再覆盖
sudo -u alpha cp -a /var/lib/prealpha /var/lib/prealpha.before-restore
sudo -u alpha cp /tmp/restore/*.db /var/lib/prealpha/          # 只覆盖数据目录的库
sudo -u alpha cp /tmp/restore/engine-*.db /opt/prealpha/vendor/OpenHer/.data/   # 改名回 chat.db 等
sudo chown alpha:alpha /var/lib/prealpha/*.db /opt/prealpha/vendor/OpenHer/.data/*.db

# 4. 起服务并确认
docker compose start app
curl -fsS localhost:8080/healthz && curl -fsS localhost:8080/readyz
```

恢复后 `readyz` 全绿才算成功；失败就把 `prealpha.before-restore` 拷回去再排查。

## 与隐私承诺的关系

隐私政策写的是「备份中的残留会在备份轮换周期内逐步覆盖」。所以：

- 保留期不要随意调长；调长等于把「删除」的最终生效时间推后。
- 账号注销（#75）会删线上各库与人格目录，但**旧备份里仍有残留**，要等 30 天轮换自然过期。这是政策里已明示的口径。
- 备份包含个人信息，权限保持 `600`、属主 `alpha`，不要放进 git 或公开对象存储。

## 已知限制

- 只在本机 `/opt/prealpha/backups`，没有异地副本；磁盘故障会一起丢。异地（对象存储 + 生命周期）后续再接。
- 没有加密（依赖磁盘与目录权限）；如需离线拷贝，先 `gpg` 再传。
- 单实例 SQLite，不支持时间点恢复（PITR）。
