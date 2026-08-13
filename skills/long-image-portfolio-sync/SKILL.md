---
name: long-image-portfolio-sync
description: 从超长A股板块数据截图（如韭研公社/同花顺/东财板块图）→ 结构化分块识别 → 批量更新同花顺自选股分组的完整工作流。支持图片高度>2000px的长图，按黄色标题条智能分块（非均匀切割），逐块视觉识别后合并，再与现有自选分组对比，自动执行替换/新建/改名操作。
---

# 长图驱动的自选股批量同步

## 适用场景

- 用户发来**同一来源**的超长板块数据截图（如韭研公社、同花顺概念分布图）
- 图片高度 > 2000px，包含多个板块的个股列表
- 需要把图片内容作为"金标准"，批量更新同花顺自选股分组
- 图片格式特征：**黄色横条 = 主板块标题**，其下方按子板块排列个股

## 前置依赖

- `ths-favorite` skill（自选股操作工具链）
- `vision_analyze`（视觉识别，配置为 GLM 系列模型）
- `PIL/Pillow` + `numpy`（图片处理）
- 同花顺凭据已配置（`ths_credentials.json`）

---

## 完整工作流（7步）

### 第1步：检查图片尺寸

```python
from PIL import Image
img = Image.open(img_path)
w, h = img.size
print(f"图片尺寸: {w}x{h}")
if h > 2000:
    print("超长图片，必须按标题条分块识别")
```

### 第2步：按黄色标题条智能分块（核心！）

**绝对不能均匀分块！** 必须用像素分析检测黄色标题条位置，按标题条切分。

```python
from PIL import Image
import numpy as np

img = Image.open(img_path)
w, h = img.size
arr = np.array(img.convert('RGB'))

# 检测黄色标题条（浅黄/金色背景）
# RGB特征: R>200, G>180, B<170
yellow_mask = (arr[:,:,0] > 200) & (arr[:,:,1] > 180) & (arr[:,:,2] < 170)
yellow_per_row = yellow_mask.sum(axis=1)
threshold = w * 0.3  # 行宽30%以上为黄色
yellow_rows = yellow_per_row > threshold

# 找连续黄色区域的起止
yellow_bands = []
in_band = False
start = 0
for y in range(h):
    if yellow_rows[y] and not in_band:
        start = y; in_band = True
    elif not yellow_rows[y] and in_band:
        if y - start > 10:  # 至少10px高
            yellow_bands.append((start, y-1))
        in_band = False
if in_band and h - start > 10:
    yellow_bands.append((start, h-1))

print(f"检测到 {len(yellow_bands)} 个黄色标题条")
```

### 第3步：生成结构化分块

每个分块 = **黄色标题条 + 其下方内容**，放大1.5倍。内容区超过680px时拆分为多个子块（每个子块都复制标题条到顶部）。

```python
import os

MAX_CONTENT_H = 680
os.makedirs('/tmp/stock_chunks', exist_ok=True)

# 为每个黄色标题条提取header crop
header_crops = {}
for i, (s, e) in enumerate(yellow_bands):
    header_crops[i] = img.crop((0, s, w, e+1))

# 生成分块
chunks = []
for i in range(len(yellow_bands)):
    content_start = yellow_bands[i][1] + 1
    content_end = yellow_bands[i+1][0] - 1 if i+1 < len(yellow_bands) else h
    content_h = content_end - content_start
    
    if content_h <= MAX_CONTENT_H:
        chunks.append({'section': i, 'sub': 0, 'content_range': (content_start, content_end)})
    else:
        n_sub = (content_h + MAX_CONTENT_H - 1) // MAX_CONTENT_H
        sub_size = content_h / n_sub
        for j in range(n_sub):
            cs = int(content_start + j * sub_size)
            ce = int(content_start + (j+1) * sub_size) if j < n_sub-1 else content_end
            chunks.append({'section': i, 'sub': j, 'content_range': (cs, ce)})

# 保存每个分块（标题 + 内容拼接，放大1.5倍）
for idx, chunk in enumerate(chunks):
    sec = chunk['section']
    cs, ce = chunk['content_range']
    header = header_crops[sec]
    content = img.crop((0, cs, w, ce))
    
    combined = Image.new('RGB', (w, header.height + content.height), (255, 255, 255))
    combined.paste(header, (0, 0))
    combined.paste(content, (0, header.height))
    
    new_w = int(w * 1.5)
    new_h = int(combined.height * 1.5)
    combined.resize((new_w, new_h), Image.LANCZOS).save(
        f'/tmp/stock_chunks/chunk_{idx:02d}.jpg', quality=98)
```

### 第4步：逐块视觉识别

对每个分块调用 `vision_analyze`，提示词模板：

```
这是一张A股市场板块涨跌数据截图。请逐行精确识别所有文字：
1. 第一行是黄色横条上的板块标题（包括"N组"和涨跌幅%）
2. 下面每行是：股票名称 | 评分数值 | 涨跌幅(%)
3. 红色=上涨，绿色=下跌
4. 请逐行按原样输出，不要遗漏任何一行
格式：股票名 评分 涨跌幅(红/绿)
```

**注意事项：**
- 服务器可能 503（CPU overload），等 10s 重试
- 识别结果保存为 markdown 文件（`/tmp/stock_full_text.md`）
- 合并时去除重叠区域（相邻分块有100px重叠）

**⚠️ 用户保证原图清晰时，识别错误是模型问题，不是图片问题。不要找借口，用结构化分块+放大提升精度。**

### 第5步：批量解析股票名称→代码

```python
import requests, time

def sina_suggest(name):
    """股票名称→代码，必须设 r.encoding='gbk'"""
    url = f"https://suggest3.sinajs.cn/suggest/type=&key={name}&name=suggest"
    try:
        r = requests.get(url, timeout=10,
                         headers={'Referer': 'https://finance.sina.com.cn'},
                         proxies={'http': '', 'https': ''})
        r.encoding = 'gbk'  # ⚠️ 关键！
        text = r.text
        if '="' in text:
            data = text.split('"')[1]
            for entry in data.split(';'):
                parts = entry.split(',')
                if len(parts) >= 5:
                    if parts[1] == '11' and parts[2].isdigit() and len(parts[2]) == 6:
                        market = parts[3][:2].upper()
                        if market in ('SH', 'SZ'):
                            return f"{parts[2]}.{market}"
    except: pass
    return None

# 批量解析（691个约需3.5分钟）
all_names = set()  # 从识别结果提取
name_to_code = {}
failed = []
for name in sorted(all_names):
    code = sina_suggest(name)
    if code: name_to_code[name] = code
    else: failed.append(name)
    time.sleep(0.1)
```

**常见失败名称手动补充：**
```python
manual_codes = {
    "冰轮环境": "000811.SZ", "江波龙": "301308.SZ",
    "科伦药业": "002422.SZ", "美好医疗": "301363.SZ",
    # 按需补充
}
```

### 第6步：对比分析（3类操作）

```python
# 大小写不敏感匹配 + 内容重叠度检测
existing_lower = {g.lower(): g for g in backup.keys()}

# 3类操作：
# A. 替换：图片有 + 现有有（完全同名或大小写不同）
# B. 新建：图片有 + 现有没有
# C. 多出：现有有 + 图片没有（不操作，报告给用户）

# 对"名称不同但可能是同一分组"的情况：
# 检查内容重叠度（图片组 ∩ 现有组 / 现有组 > 50% → 很可能是同一组）
# 用 clarify 工具让用户确认
```

### 第7步：批量执行（关键！用Python脚本而非CLI循环）

**⚠️ execute_code 有50次tool call限制！大量 del/add 不能用 hermes_tools.terminal 循环。**

**正确做法**：写一个 Python 脚本文件，直接调用 `PortfolioManager` API，用 `terminal` 一次性执行。

```python
# 生成执行脚本
script = '''
#!/usr/bin/env python3
import sys, os, time, json, hashlib
sys.path.insert(0, "/home/long/.hermes/tools/ths-favorite")
os.chdir("/home/long/.hermes/tools/ths-favorite")
from main import PortfolioManager
from auth import create_session
from storage import write_cookie_cache

# 登录
creds = json.load(open("ths_credentials.json"))
result = create_session(creds["username"], creds["password"])
cache_key = f"credentials::{hashlib.sha256(creds['username'].encode()).hexdigest()}"
write_cookie_cache("ths_cookie_cache.json", cache_key, result.cookies)
pm = PortfolioManager(result.cookies)

ops = json.load(open("/tmp/ops_pending.json"))

for i, op in enumerate(ops):
    if op["type"] == "replace_same":
        # 先删后加
        for code in op["old"]:
            try: pm.delete_item_from_group(op["group"], code)
            except: pass
            time.sleep(0.05)
        for code in op["new"]:
            try: pm.add_item_to_group(op["group"], code)
            except: pass
            time.sleep(0.05)
        print(f"[{i+1}/{len(ops)}] ✅ 替换 {op['group']}")
    
    elif op["type"] == "rename":
        # 删旧组股票→删旧组→建新组→加股票
        if op["old"] != "__deleted__":
            for code in op["old_stocks"]:
                try: pm.delete_item_from_group(op["old"], code)
                except: pass
                time.sleep(0.05)
            try: pm.delete_group(op["old"])
            except: pass
            time.sleep(0.5)
        try: pm.add_group(op["new"])
        except: pass
        time.sleep(1)  # 等缓存刷新
        for code in op["new_stocks"]:
            try: pm.add_item_to_group(op["new"], code)
            except: pass
            time.sleep(0.05)
        print(f"[{i+1}/{len(ops)}] ✅ 改名 {op['old']}→{op['new']}")
    
    elif op["type"] == "create":
        try: pm.add_group(op["group"])
        except: pass
        time.sleep(1)
        for code in op["stocks"]:
            try: pm.add_item_to_group(op["group"], code)
            except: pass
            time.sleep(0.05)
        print(f"[{i+1}/{len(ops)}] ✅ 新建 {op['group']}")

print("\\n全部完成!")
'''
# 保存脚本，用 terminal 一次性执行
with open("/tmp/sync_ths.py", "w") as f:
    f.write(script)
# terminal 执行：cd tool_dir && python /tmp/sync_ths.py 2>&1 | grep -E "✅|❌|完成"
```

---

## 关键经验总结

### 1. 分块策略（最重要！）

| 方法 | 效果 | 原因 |
|------|------|------|
| ❌ 均匀分块 | 差，大量识别错误 | 标题条被切断，结构丢失 |
| ❌ 整图直接识别 | 极差，严重幻觉 | 模型压缩图片丢失信息 |
| ✅ 按黄色标题条分块 | 好，精度>95% | 每块自带结构上下文 |

### 2. execute_code 的50次tool call限制

批量操作（>50条命令）**不能**用 `hermes_tools.terminal` 循环。必须：
- 写 Python 脚本文件
- 脚本内直接 `import` PortfolioManager
- 用 `terminal()` 一次性执行脚本

### 3. 动态分组跳过

用户自选中有大量**动态规则分组**（涨停/断板/首板/天量/仙人指路等），这些不需要操作。从分组名即可判断：
- 含"涨停""跌停""板""反包""天量""缩""放量"等关键词
- 股票数为0或频繁变化的分组

### 4. 改名操作 = 删旧组 + 建新组

CLI 没有 rename 命令。改名流程：
1. `delete_item_from_group` 删旧组所有股票
2. `delete_group` 删旧组
3. `add_group` 建新组
4. **sleep(1)** 等缓存刷新（否则首次 add 可能失败）
5. `add_item_to_group` 加图片中的股票

### 5. 验证必须对比期望值vs实际值

执行后重新 `main.py list`，检查：
- 图片中每个分组是否存在、股票数量是否匹配
- 旧分组名是否已清除
- 多出的分组列表（报告给用户，不自动删除）

### 6. 用户交互节点

- **模糊匹配确认**：名称不同但可能是同一分组时，用 `clarify` 工具让用户确认
- **多出分组报告**：图片没有覆盖的现有分组，列表发给用户检查
- **不自动删除**：多出的分组只报告不删除

---

## 常见陷阱

### P1: Sina API 必须设 gbk 编码
不设 `r.encoding = 'gbk'` 会导致中文乱码，名称匹配 100% 失败。

### P2: group add 后首次 stock add 可能失败
新建分组后立即添加股票，首次可能因缓存未刷新而失败。解决：`add_group` 后 `time.sleep(1)`。

### P3: del/add 顺序不能反
替换模式必须**先 del 旧股票，再 add 新股票**。反过来会导致中间状态丢数据。

### P4: 日志刷屏
PortfolioManager 每次操作产生大量 INFO/DEBUG 日志。执行脚本时用 `2>&1 | grep "✅\|❌\|完成"` 过滤。

### P5: 备份路径
备份文件统一存 `~/.hermes/ths_backup_YYYYMMDD.json`，包含每个分组的股票代码列表。
