---
name: em-favorite
description: 使用 em-favorite 管理东方财富自选股分组（查询、增删股票、置顶、分组 CRUD），支持环境变量配置与 --dry-run 预览。
---

# 东方财富自选股管理 (em-favorite)

## 配置解析顺序

1. 环境变量 `EMFAVORITE_HOME` 指定的目录（读取其中的 `config.json`）
2. 当前工作目录下的 `./config.json`
3. `~/.config/agent-finance-kit/em-favorite/config.json`

复制 `em-favorite/config.example.json` 为 `config.json` 后填入浏览器 Cookie，切勿提交。

## 常用命令

```bash
# 离线预览（不发网络请求）
uv run --with requests python em-favorite/main.py stockadd -g "自选股" 600519.SH --dry-run

# 在线查询与验证（需有效 Cookie）
uv run --with requests python em-favorite/main.py verify
uv run --with requests python em-favorite/main.py list
```

## 安全边界

- 接口错误、非 200 状态或解析失败均会抛出 `EastMoneyError` 并返回非零退出码。
- 离线 CI 不测试真实 Cookie 登录与线上接口写入；不含实盘下单功能。
