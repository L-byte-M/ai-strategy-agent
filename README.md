# AI 策略收益比赛查询助手

把「收益比赛 CSV 榜单」封装成 16 个受约束工具的 ReAct + Function Calling 对话式查询助手。投研与策略人员不写代码，用自然语言就能问出排名、跨期收益、无效策略等结论。

本仓库为脱敏演示版：全部 CSV 为合成数据（见文末「数据说明」），不含任何公司数据、账号或内网地址。

---

## 一、功能特性

- 自然语言查询：单期排名、跨期收益、两人对比、无效策略统计
- 多轮追问："他上一期多少名""这个选手呢"这类省略主语的问法由会话槽位补全
- 口径保证：无效成绩不参与排名与极值，但仍返回原始数值和无效原因
- 过程可见：SSE 分阶段推送工具调用与结果摘要，前端实时展示查询链路
- 零构建前端：原生 JS + 本地 Vue 3，无外网依赖

## 二、架构

```
┌──────────────────────────────────────────────────────────────────┐
│  浏览器（frontend/index.html，原生 JS + 本地 vendor 的 Vue 3，零构建零外网）
│  ├─ POST /api/session      拿 session_id                          │
│  ├─ POST /api/chat         发问题，读 SSE 事件流                   │
│  └─ GET  /api/health       展示模型 / 数据 / 会话状态              │
└───────────────────────────────┬──────────────────────────────────┘
                                │ text/event-stream
┌───────────────────────────────▼──────────────────────────────────┐
│  FastAPI（backend/main.py）                                       │
│  ├─ /api/chat      → StreamingResponse(agent.run_agent)           │
│  ├─ /api/session   → 会话创建 / 清理                               │
│  ├─ /api/refresh   → 只重载本地 CSV（无远程拉取）                  │
│  └─ /               → 静态页 + /static                            │
└───────────────────────────────┬──────────────────────────────────┘
                                │
┌───────────────────────────────▼──────────────────────────────────┐
│  Agent 层（backend/agent.py）                                     │
│  ├─ 会话槽位     current_player / current_period / return_type     │
│  ├─ 上下文管理   token 估算 → 压缩旧工具结果 → 丢弃最老对话对       │
│  ├─ 循环上限     最多 10 轮，防死循环                              │
│  ├─ 并发护栏     Semaphore(LLM_MAX_CONCURRENCY)，超出提示排队       │
│  └─ 兼容层       从正文里捞"文本版 tool_calls"（弱模型兜底）        │
└───────────────────────────────┬──────────────────────────────────┘
                                │ dispatch_tool(name, args)
┌───────────────────────────────▼──────────────────────────────────┐
│  工具层（backend/tools.py，16 个工具 + TOOL_REGISTRY）             │
│  ├─ 单点查询 get_player_return / get_player_by_value              │
│  ├─ 跨期查询 get_player_history / _best / _worst / _rank_summary   │
│  ├─ 榜单查询 get_period_ranking / _top / _bottom / _rank_range     │
│  ├─ 跨期榜单 get_global_ranking / compare_players                 │
│  ├─ 质量分析 get_invalid_strategies / _player_invalid / _stats     │
│  └─ 元信息   get_period_list                                      │
└───────────────────────────────┬──────────────────────────────────┘
                                │ pandas 读 CSV（启动时一次性载入内存）
┌───────────────────────────────▼──────────────────────────────────┐
│  backend/data/*.csv（21 期合成榜单）+ _meta.json（各期截止日期）    │
└──────────────────────────────────────────────────────────────────┘
```

一次问答的时序：`user → [thinking] → LLM 决定工具 → [tool_call] → 执行 → [tool_result] → … → [answer] → [done]`，每个环节都是一个 SSE 事件，前端据此渲染"正在分析 / 调用了什么工具 / 流式回答"。

---

## 三、快速开始

环境：Python 3.10+（Windows / macOS / Linux 均可），无需数据库、无需构建前端。

```bash
git clone <this-repo>
cd ai-strategy-agent

cd backend
python -m venv .venv && .venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                              # macOS/Linux: cp
# 编辑 .env，填入 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL
python main.py                                      # 默认 8000，可用 PORT=8010 修改
```

若 `python` 不是 3.10+（例如 Windows 上只装了 Microsoft Store 的占位符），用解释器完整路径执行最后一条命令即可，例如 `E:\ProgramData\anaconda3\python.exe main.py`。

打开 <http://localhost:8000/> 即可提问。健康检查：<http://localhost:8000/api/health>。

LLM 走任意 OpenAI 兼容接口，`.env` 里改三行就能切换：

| 方式 | LLM_BASE_URL | LLM_MODEL |
|------|--------------|-----------|
| DeepSeek | `https://api.deepseek.com` | `deepseek-chat` |
| 本地 Ollama | `http://localhost:11434/v1` | `qwen2.5:7b-instruct` |

不配 LLM 也能跑评测的工具层部分：`cd backend && python eval.py --tools`。

### API Key 配置

本仓库**不含任何密钥**，`.env` 已被 `.gitignore` 忽略，只提交 `.env.example` 模板。

- **没有 Key 时**：`eval.py --tools` 全部 100 条用例可跑通，`/api/health` 可看到数据装载情况，前端页面可打开；只有对话功能会返回 401，这是预期行为。
- **有 Key 时**：`cp backend/.env.example backend/.env` 后填入自己的 `LLM_API_KEY`，无需改任何代码。
- Key 仅保存在本地 `.env`，不会随仓库分发；私有 Key 不建议写入 GitHub Secrets 供外部访客使用，那是给 CI 用的。

---

## 四、设计取舍

### 1）把"业务口径"下沉到工具层，而不是写进 Prompt

收益比赛最容易出错的地方不是取数，而是**口径**：

- 总收益有效的定义是「IM-日内多、IM-日内空、总收益三者都有效」，任一子策略无效则总收益整体无效；
- 无效选手不参与排行榜、极值、对比，但**仍然要展示其收益数值**并注明原因；
- `rank` 一律指"有效榜单排名"，而 CSV 里的原始名次不是这个含义。

这些规则如果交给 LLM 推理，模型会算错、会脑补、会自己相加。因此做法是：**工具层直接返回结论字段**——`is_valid`、`invalid_reason`、`value_display`、有效榜 `rank`、`best_rank`/`worst_rank`/`champion_count` 都由 Python 算好，Prompt 里只规定"展示必须用 `value_display`、禁止自行换算"。模型退化成一个"选工具 + 组织语言"的角色，错误面被压缩到工具选择这一层。

`get_player_by_value`（按收益数值反查选手）同样用于避免"由模型在 72 行数据中目视查找 8.77%"这类不可靠操作。

### 2）上下文四级管理

多轮工具调用会让消息列表迅速膨胀（每次工具返回都是整段 JSON）。这里用四级策略，从轻到重：

1. **会话槽位**：把 `current_player` / `current_period` / `current_return_type` 抽成结构化槽位，随每轮 system prompt 注入。用户只说"那第二期呢"也能接上，避免把整段历史反复塞进上下文。
2. **token 估算**：中文按 2 token/字、英文按 4 字符/token 粗估，阈值 6000；超阈值才触发后续动作。
3. **旧工具结果压缩**：累积超过 4 条 tool 消息，就把最早一组「assistant(tool_calls) + tool 结果」压成一条摘要（工具名 + 参数 + 结果前 100 字）。
4. **丢弃最老对话对**：压缩到极限仍超阈值时，成对删除最早的 user→assistant，但保留压缩摘要。

### 3）护栏（不让模型自由发挥的地方）

- **范围护栏**：system prompt 明确只回答本比赛数据相关问题，对投资建议/闲聊/编程直接拒绝，且不调用工具。
- **循环护栏**：单次提问最多 10 轮工具调用，超限直接报错，防死循环。
- **参数护栏**：`top_n` 在 Agent 层硬截断到 20，避免模型要"完整榜单"时把几百行塞进上下文。
- **并发护栏**：`asyncio.Semaphore` 限制同时处理的提问数，超出的先收到 `queueing` 事件；避免多人同时用把 LLM 配额打满。
- **文本工具调用兼容**：本地小模型常把工具调用写进正文，`_parse_text_tool_calls` 会从 ```json``` / `<tool_call>` 中捞出调用并纠正为标准 `tool_calls`；同时 `_is_probably_raw_tool_payload` 防止把这段 JSON 直接展示给用户。

### 4）SSE 而不是 WebSocket

单向流式、无需重连与心跳管理，浏览器原生 `EventSource`/`fetch` 即可消费；事件语义化为 `thinking / tool_call / tool_result / answer / done / error / queueing`，前端可以做"过程可见但不泄漏推理"的展示——用户看到的是"正在查询第 1 期排行榜"，而不是模型的思维链。`answer` 事件按 delta 增量输出，首字延迟显著低于整段返回。

---

## 五、评测

评测用例：`backend/eval/qa.jsonl`，**100 条用例 / 115 轮**：

- **85 条单轮**：覆盖全部 16 个工具的主要分支（单期收益、跨期历史、单期排行、最高/最低、两人对比、无效策略统计、期数列表、区间/倒数、排名摘要、按数值反查等）
- **15 条多轮（每条 2 轮）**：同一 `session_id` 连续追问，验证上下文是否生效——包括代词指代（"他第二期排第几？"）、省略主语（"王二呢？"）、延续期数（"第四名到第六名呢？"）、切换收益类型（"那 IM-日内多呢？"）、追问总数（"一共多少条？"）

所有期望值均由合成数据**实际计算**得到，不是手写估计。

两种模式都不需要外网：

```bash
cd backend
python eval.py --tools            # 纯工具层：逐条 dispatch_tool，校验工具名 + 关键字段数值
python eval.py --agent            # 端到端：真跑 agent.run_agent，解析 SSE 统计链路指标
python eval.py --agent --repeat 3 # 跑 3 轮取均值（模型输出有随机性，单轮数字不稳定）
```

`--tools` 实际运行结果（Python 3.11.18，`conda create -n aiagent python=3.11` + `pip install -r requirements.txt`）：

```
用例数: 115（100 条用例，含 15 条多轮）
工具选择正确率: 115/115 (100.00%)
数值断言通过率: 199/199 (100.00%)
整条用例通过率: 115/115 (100.00%)
失败用例清单: 无
```

`--agent` 实际运行结果（模型 `deepseek-chat`，`temperature=0`，100 条用例 / 115 轮）：

```
用例数: 100（轮数 115）
工具调用成功率: 114/114 (100.00%)
平均工具轮次: 0.99
答案数值命中率: 113/113 (100.00%)
失败用例清单: 无
```

> 100% 是 5 轮迭代后的结果，期间评测暴露并修复了 5 个真实缺陷：

| 轮次 | 现象 | 根因 | 修复 |
|------|------|------|------|
| 1 | 列举 42 条却没说总数 | 提示词缺少"先给总数"约束 | `prompt.md` 增加列举类 / `count` 类规则 |
| 2 | 三轮失败用例各不相同 | 调用未设 `temperature`，走默认值 1.0 | 新增 `LLM_TEMPERATURE`，默认 0 |
| 3 | 按数值查找反复返回"共 0 条" | **`tolerance` 参数在工具里实现了，但 Schema 未暴露给模型** | `schema.py` 补参数描述（"±0.5 个百分点" → 0.005） |
| 4 | 12/115 轮判定失败，但回答实际正确 | 断言用 `str(x)` 把"备选表达列表"转成了字符串 | 断言层支持同义备选 + 空白/全角归一化 |
| 5 | "黄三在榜上吗"判负 | **用例歧义**：模型理解为整张榜单（黄三确实在榜，第 56 名），断言却限定前三 | 改为"进前三了吗" |

第 3 条的根因在工具描述本身：参数在工具里实现了，但没有写进 Schema，模型无从知道它存在。第 4、5 条属于断言层问题，先修正断言再评估模型。

结果表：

| 指标 | --tools | --agent |
|------|---------|---------|
| 用例数 / 轮数 | 115 | 100 / 115 |
| 工具选择正确率 | **100.00%（115/115）** | — |
| 数值断言通过率 | **100.00%（199/199）** | — |
| 整条用例通过率 | **100.00%（115/115）** | — |
| 工具调用成功率 | — | **100.00%（114/114）** |
| 平均工具轮次 | — | **0.99** |
| 答案数值命中率 | — | **100.00%（113/113）** |

工具层工程指标（实测，无模型参与）：

| 指标 | 值 |
|------|-----|
| 数据规模 | 21 期 / 1615 行 / 16 字段 |
| 冷启动加载 | 170 ms |
| 单次工具调用 | p50 1.45 ms / p95 75.6 ms（200 次采样） |
| 最慢工具 | `get_invalid_stats` 81 ms、`get_global_ranking` 58 ms、`get_period_list` 49 ms |
| 上下文压缩 | 46 → 9 条消息，13073 → 5949 token（压缩 54.5%），耗时 47 ms |
| 单线程吞吐 | 86 QPS（400 次调用 4.6 s） |

> 并发从 1 线程加到 8 线程，QPS 反而从 86 降到 66：工具层是 pandas 聚合，属 CPU 密集，受 GIL 限制不随线程数线性扩展。要提升吞吐需改成多进程或预聚合缓存，当前数据量（1615 行）下单线程已足够。

启动冒烟测试（同一环境实际请求 `/api/health`）：

```json
{"version":"2.2","tool_count":16,
 "data":{"rows":1615,"periods":[1,2,3,...,21],"players":105,"latest_data_date":"2026-07-27"}}
```

> 上表均为本地实测输出。`--tools` 不依赖模型；`--agent` 需自备 OpenAI 兼容接口，仓库不预设任何 Key。


---

## 六、项目结构

```
ai-strategy-agent/
├─ backend/
│  ├─ main.py            # FastAPI 入口：/api/chat、/api/session、/api/refresh、/api/health、静态页
│  ├─ agent.py           # ReAct 循环：会话槽位、上下文压缩、并发控制、SSE 事件
│  ├─ tools.py           # 16 个工具 + TOOL_REGISTRY + CSV 载入/口径统一
│  ├─ schema.py          # OpenAI Function Calling 工具描述（供模型看）
│  ├─ prompt.md          # system prompt：口径、歧义消解、调用纪律
│  ├─ eval.py            # 离线评测：--tools / --agent
│  ├─ eval/qa.jsonl      # 100 条评测用例（期望值由数据计算得出）
│  ├─ log_config.json    # uvicorn 日志配置
│  ├─ requirements.txt
│  ├─ .env.example       # 配置模板（.env 不入库）
│  └─ data/              # 21 期合成榜单 CSV + _meta.json
├─ frontend/
│  └─ index.html         # 单文件前端：本地 Vue3 + marked（vendor/），SSE 流式渲染
├─ .gitignore
├─ LICENSE               # MIT
└─ README.md
```

---

## 七、数据说明

`backend/data/` 下的 21 个 CSV 与 `_meta.json` 是**完全合成的数据**：

- 选手姓名由"常见姓氏 + 汉字数字"生成（如 `张三`、`李四`、`马一`），不对应任何真实个人；
- 收益、交易次数、无效原因（信号数组过短、回测失败、开仓方向错误、品种错误等）为模拟值，仅保留原业务的**数据形态与错误类型分布**，数值无实际意义；
- 期数（21 期）、每期人数（69–92 人）与字段结构保留真实业务形态，方便演示与评测。

原始项目中的平台域名、登录账号、密码、内网接口与真实榜单**均已移除**，本仓库不包含任何可用于访问原系统的信息。

## License

MIT，详见 [LICENSE](LICENSE)。
