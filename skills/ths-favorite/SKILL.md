---
name: ths-favorite
description: 使用 ths-favorite 管理同花顺自选股分组（查询、增删股票、创建/删除/分享分组），支持移动端凭据登录与 Cookie 缓存。
---

# 同花顺自选股管理 (ths-favorite)

## 安装与测试（推荐 `uv`）

```bash
cd ths-favorite
uv venv .venv
uv pip install --python .venv/bin/python -e ".[cli]" pytest
PYTHONPATH=. .venv/bin/pytest -v tests
```

## 配置说明

- 凭据模板：`ths-favorite/ths_credentials.example.json`（复制为 `ths_credentials.json` 后填写，切勿提交）。
- Cookie 缓存以 `0600` 权限原子写入 `ths_cookie_cache.json`（仅存 Cookie 与时间戳，不落盘明文密码）。
- 注意：网页端浏览器导出的 Cookie 与移动端 API（`ugc.10jqka.com.cn`）认证体系不互通；遇 `401` 时需通过 `auth.py` 移动端登录流程获取或注入移动端 Cookie。

## 常用命令

```bash
uv run --python ths-favorite/.venv/bin/python ths-favorite/main.py list
uv run --python ths-favorite/.venv/bin/python ths-favorite/main.py list -g "<分组名或ID>"
uv run --python ths-favorite/.venv/bin/python ths-favorite/main.py self list
```

## 安全边界

- 涉及批量增删前先备份全量分组快照，并遵循默认只读预览、人工确认、写后回读。
- 严禁操作 `波段` 等手管保护组，严禁实盘下单。
- 离线 CI 不验证真实登录与云端写入。
