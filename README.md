# Agent Finance Kit

一套面向 AI Agent 的中国 A 股自选股管理工具集。支持同花顺、东方财富双平台自选股 CRUD，以及问财 AI 选股分析。

专为 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 等 AI 框架设计，也可作为独立 CLI 使用。

## 工具列表

| 工具 | 说明 |
|------|------|
| **[ths-favorite](./ths-favorite)** | 同花顺自选股管理（分组增删改、股票增删、动态分组、自选股实时同步） |
| **[em-favorite](./em-favorite)** | 东方财富自选股管理（分组增删改、股票增删、置顶，API 全逆向） |
| **[iwencai-chat](./iwencai-chat)** | 问财 AI 对话（逆向 SSE 接口，获取自然语言选股分析） |
| **[long-image-portfolio-sync](./skills/long-image-portfolio-sync)** | 长图→智能分块→视觉识别→批量更新自选股分组 |

## 快速开始

### 1. ths-favorite（同花顺）

```bash
cd ths-favorite
pip install -e .

# 配置认证（二选一）
# 方式 A：账号密码
cp ths_credentials.example.json ths_credentials.json
# 编辑填入你的同花顺手机号和密码

# 方式 B：浏览器 Cookie 注入（更安全）
# 从同花顺移动端或网页版提取 Cookie

# 使用
python main.py list                    # 列出所有分组
python main.py self list               # 查看自选股（实时）
python main.py stock add "AI应用" 600519.SH  # 添加股票
python main.py group add "新能源"            # 创建静态分组
python main.py group add "涨停板" -q "今日涨停"  # 创建动态分组（问财条件）
```

### 2. em-favorite（东方财富）

```bash
cd em-favorite

# 配置认证（只需 Cookie）
cp config.example.json config.json
# 编辑填入从 quote.eastmoney.com/zixuan 提取的 Cookie

# 使用
python main.py list                    # 列出所有分组
python main.py listgroup -g "自选股"    # 查看分组股票
python main.py stockadd -g "自选股" 600519 000001  # 添加股票
python main.py groupadd "新能源"       # 创建分组
```

### 3. iwencai-chat（问财 AI）

```bash
cd iwencai-chat

# 配置认证
cp wencai_cookie.example.json wencai_cookie.json
# 编辑填入从 www.iwencai.com 提取的 Cookie

# 使用
python iwencai_chat.py "贵州茅台筹码分布"
python iwencai_chat.py "今日涨停个股有什么共性"
```

## 功能特性

### ths-favorite
- ✅ 账号密码自动登录 + Cookie 注入双模式
- ✅ 静态分组 CRUD（创建/删除/重命名）
- ✅ **动态分组创建**（一句话问财条件 → 自动选股分组）
- ✅ 股票添加/删除（支持 A 股/港股/美股/ETF/北交所）
- ✅ 自选股实时同步（V2 API，强制刷新无缓存）
- ✅ 分组分享

### em-favorite
- ✅ 只需 Cookie（appkey 全局硬编码，无需提取）
- ✅ 分组 CRUD（创建/删除/重命名）
- ✅ 股票添加/删除（支持 A 股/港股/美股/ETF/板块）
- ✅ 股票置顶
- ✅ PortfolioManager 类（用于批量脚本操作）
- ✅ 完整的 API 逆向（12 个端点）

### iwencai-chat
- ✅ SSE 流式接口（实时输出）
- ✅ 深度思考模式
- ✅ 无第三方依赖（纯标准库）

## Agent 集成

每个工具目录下包含 Hermes Agent 的 SKILL.md，描述了 Agent 调用规范。也可用于其他 AI 框架（Claude Code、Cursor 等）。

## API 逆向参考

| 平台 | API 端点 | 协议 |
|------|---------|------|
| 同花顺 | `ugc.10jqka.com.cn/optdata/selfgroup/` | REST + Cookie |
| 同花顺自选股 | `t.10jqka.com.cn/newcircle/group/` | REST + Cookie |
| 东方财富 | `myfavor.eastmoney.com/v4/webouter/` | JSONP + Cookie |
| 问财 AI | `www.iwencai.com/gateway/aime/stream-query` | SSE + Cookie |

## 致谢

- [sunnysab/ths-favorite](https://github.com/sunnysab/ths-favorite) — ths-favorite 的原始实现
- [zvtvz/eastmoneypy](https://github.com/zvtvz/eastmoneypy) — 东财 API 逆向参考

## License

MIT
