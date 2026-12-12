# 本地后端与可选适配器（2.9）

这一版把六个"依赖外部账号/客户端插件"的能力换成了本机可独立运行的实现。
本文说明每个后端的边界、开关和降级方式。

原则：**能力要么真能跑，要么明确报错**。没有"看起来成功"的空返回。

---

## 1. 公开订阅后端（C07 / C08）

| | |
|---|---|
| 代码 | `_shared/skillkit/feeds.py`、`04_techradar/scripts/collect_feeds.py` |
| 入口 | `python:ksk_platform.capabilities:collect_feeds`（`action=collect\|probe`） |
| 凭据 | **不需要** |
| 依赖 | 仅标准库（`xml.etree` / `email.utils`），无 feedparser |

支持 RSS 2.0、Atom 1.0、RSS 1.0(RDF)。增量用 `ETag`/`Last-Modified`，`304` 视为未变更；
服务端不支持条件请求时按条目 `guid` 二级去重。

```bash
# 用内置 6 个公开源
.venv/bin/python 04_techradar/scripts/collect_feeds.py --db 04_techradar/data/techradar.db

# 用自己的清单（格式见下）
.venv/bin/python 04_techradar/scripts/collect_feeds.py --db ... --config my_feeds.yaml

# 只看能不能抓，不写库
.venv/bin/python 04_techradar/scripts/collect_feeds.py --feed https://example.com/rss --dry-run
```

`04_techradar/data/feeds.yaml`：

```yaml
feeds:
  - id: my_blog
    name: My Blog
    url: https://example.com/feed.xml
    kind: rss          # 留空则自动识别
    category: tech
    enabled: true
```

**边界**：入库记录带 `extra.channel="public-rss"`。这条通道不读取任何人的私有订阅。
Folo（`collect_folo.py`）与 Reddit（`collect_reddit.py`）的认证适配器仍在原位，
凭据缺失时它们只让自己那条通道 `AUTH_REQUIRED`/`BLOCKED`，不影响公开通道。

> Reddit 的公开 RSS 在本机实测返回 404（官方已收紧），所以没有把它写成"能用"。
> 社区类情报由上面的公开订阅通道承载。

---

## 2. 本地笔记后端（C10）

| | |
|---|---|
| 代码 | `ksk_platform/notes.py` |
| 入口 | `python:ksk_platform.capabilities:manage_notes` |
| 存储 | 每篇笔记一个 `.md`（YAML frontmatter），SQLite 只做索引 |
| 默认目录 | `<repo>/.ksk/notes`（可用 `root` 参数覆盖） |

```python
from ksk_platform.notes import MarkdownNoteBackend
with MarkdownNoteBackend("~/.ksk/notes") as nb:
    nb.create("会议记录", "决定先做 C 端。", tags=["work"])
    nb.search("会议")          # CJK 自动降级 LIKE
    nb.backup("backup.zip")    # 只打包 .md，不依赖索引库
    nb.import_dir("~/Downloads/obsidian-export")   # 只读源目录
```

设计要点：

- **文件是唯一真相**。删掉 `.index.db` 会从 `.md` 自动重建；索引损坏时自动挪成
  `.index.db.corrupt-<时间戳>` 再重建，笔记本身不受影响。
- **CJK 检索**：FTS5 的 `unicode61` 会把整段中文当一个 token，所以查询含 CJK 时
  自动降级 `LIKE`（命中标记 `engine: "like"`）。
- **归档不删除**：`archive()` 移到 `.trash/`，`restore()` 可救回。
- **导入不改源目录**：`import_dir()` 默认 dry-run 之外只读源文件。

接 Obsidian / Joplin / 外部 MCP：实现 `NoteBackend` 协议即可，调用方不用改。

---

## 3. 本地办公文档后端（C12）

| | |
|---|---|
| 代码 | `ksk_platform/office.py` |
| 入口 | `python:ksk_platform.capabilities:office_task` |
| 依赖 | python-docx / openpyxl / python-pptx / pypdf（均为可选） |

```python
from ksk_platform import office
office.available()                       # {'docx': True, 'openpyxl': True, ...}
office.write_docx("a.docx", ["# 标题", "正文"], title="周报")
office.write_xlsx("b.xlsx", {"数据": [["名称", "数量"], ["苹果", 3]]})
office.write_pptx("c.pptx", [{"title": "第一页", "bullets": ["要点"]}], title="封面")
office.read_pdf("d.pdf").text
office.batch(["a.docx", "b.xlsx"], operation="check")
```

安全约束：

- `write_*` 默认**拒绝覆盖**已有文件，必须显式 `overwrite=True`。
- 缺库时抛 `BackendUnavailable`，消息里带 `pip install` 命令。
- `integrity_check()` 不抛错：文件头（`PK` / `%PDF`）、能否解析、读到多少字，一起报。

---

## 4. 飞书适配器（C11）

| | |
|---|---|
| 代码 | `ksk_platform/lark.py` |
| 入口 | `python:ksk_platform.capabilities:lark_task` |
| 凭据 | `LARK_APP_ID` / `LARK_APP_SECRET`（环境变量或 `.env`） |

```python
from ksk_platform.lark import LarkAdapter
a = LarkAdapter()
a.auth_status()                     # 无凭据 → {'state': 'missing', 'unblock': {...}}
a.send_text("oc_xxx", "早上好")      # 无凭据 → LarkAuthRequired
```

- 换 token 带缓存（默认 7000s），401/403/429 与"HTTP 200 但业务码非 0"分别归类。
- `transport` 可注入，`MockTransport` 让测试完全离线。
- **不伪造企业授权**：拿不到就报 `LarkAuthRequired`，并在 `unblock` 里写清需要哪几步
  （建应用 → 写 `.env` → 开通 im/docx 权限 → 管理员审核）。

生产接法：

```bash
# .env
LARK_APP_ID=cli_xxxxxxxx
LARK_APP_SECRET=xxxxxxxx
```

---

## 5. 浏览器（C01）

| | |
|---|---|
| 入口 | `python:ksk_platform.capabilities:browser_task` |
| 依赖 | playwright + chromium |

```bash
.venv/bin/pip install playwright
.venv/bin/playwright install chromium
```

`action=status` 返回可用性与 unblock；`action=render` 支持 `url` / `selector` /
`screenshot` / `headless` / `wait_until`。SSR 页面仍走轻量的 `crawler.extract_any`，
只有 JS 壳页面才需要真的开浏览器。

---

## 6. 能力状态语义

| 状态 | 含义 |
|---|---|
| `PASS` | 当前声明的运行模式已实现并由测试证明 |
| `PARTIAL` | 核心在，但有实质缺口 |
| `BLOCKED` | 因真实外部条件（凭据/授权/平台）无法运行 |
| `VERIFIED_OFFLINE` | 离线验证通过，外部在线服务未验证 |
| `DISCOVERED` | 仅记录，未接入 |

非 PASS 条目在 `ksk capabilities` 输出里会带 `unblock{kind,needs,steps,verified_without}`，
`verified_without` 说明"没有这个条件时行为是否仍然正确"。
