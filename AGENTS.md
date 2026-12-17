# AGENTS.md — `csconf-papers`

## 仓库定位与目的

本仓库基于 11 个系统与数据库顶会（SOSP、OSDI、ATC、NSDI、EuroSys、ASPLOS、SIGMOD、VLDB、SIGCOMM、MobiCom、MLSys）及追踪学者的上游同步论文数据，**用于在本地整理论文相关信息、建立摘要索引与按需缓存 PDF，方便后续查阅、筛选与深度分析**。

详尽的调研操作手册另见 [agent.md](agent.md)。

---

## 目录与数据约定

| 路径 | 用途 | 是否进 Git |
|---|---|---|
| `data/{year}/{VENUE}.json` | 会议录用论文元数据（标题、作者、`doi`、`url`、`pdf_url`、`pdf_source`、`arxiv_id`） | 是（上游同步） |
| `data/index.json` | 各会议 JSON 清单、`paper_count` 与 `sha256` | 是（上游同步） |
| `data/researchers.json` | `researchers.yaml` 所列学者的近期 arXiv 论文 | 是（上游同步） |
| `papers/{year}/{VENUE}.md` | 人类可读的会议论文列表 | 是（上游同步） |
| `venues.yaml` / `researchers.yaml` | 会议 DBLP 映射与追踪学者配置 | 是（上游同步） |
| `csconf/` & `update.py` | 上游数据抓取、补全与渲染模块 | 是（上游同步） |
| `tests/` | `csconf/` 单元测试（默认跳过 `network` 标记） | 是（上游同步） |
| `research_cache.py` | 零第三方依赖的本地缓存工具（摘要索引、离线检索、按需下载 PDF） | 是（本地工具） |
| `cache/abstracts.json` | 本地论文摘要索引（由 `research_cache.py` 增量生成） | 否（`.gitignore`） |
| `pdfs/{year}/{VENUE}/{slug}.pdf` | 按需下载的本地 PDF 缓存 | 否（`.gitignore`） |

---

## 核心原则

1. **先离线筛选，再按需下载**：严禁全量批量下载所有论文 PDF（既浪费空间，也会触发 USENIX 限流与 ACM 403 封禁）。
2. **摘要优先**：做方向调研、相关性筛选、横向盘点与信息整理时，优先使用 `cache/abstracts.json` 与 `data/*/*.json`，无需碰外网。
3. **PDF 本地缓存复用**：精读或深度分析论文时，先将目标论文下载到 `pdfs/`，再用本地文件读取工具直接阅读该 PDF，避免重复网络请求。
4. **保持与上游同步无冲突**：研究产生的摘要索引、PDF 与分析产出不要修改 `data/`、`papers/` 下的上游同步文件（本地缓存一律放在 `cache/` 与 `pdfs/`）。
5. **作者身份区分**：DBLP 同名作者带有四位数字后缀（如 `Li Jiang 0002`）。展示时使用 `display_name`，做作者身份匹配与统计时使用 `name` 或 `pid`。

---

## 标准查阅与分析工作流

### 1. 查看本地缓存状态
```bash
python3 research_cache.py status
```

### 2. 离线检索论文与摘要（不发起网络请求）
```bash
python3 research_cache.py search "kv cache" --limit 20
python3 research_cache.py search "file system" --venue OSDI --year 2026
python3 research_cache.py search --author "Matei Zaharia"
```
输出包含唯一索引键 `key`（如 `2026/OSDI/1a2b3c4d5e6f`）、`pdf` 缓存状态（`CACHED` 或 `pdf_source` 类型）、`arxiv` ID 与 `abstract` 摘要。

### 3. 按需下载目标论文 PDF
```bash
python3 research_cache.py fetch-pdf "DeLFS: A Decentralized Log-Structured" --venue OSDI --year 2026
```
若匹配到多篇，可加 `--first` 或改用更精确的标题关键词 / `key`。

**下载与异常处理规则**：
- `pdf_source` 为 `source`（如 PVLDB）、`arxiv-derived`、`usenix-derived` 时，直接从 `pdf_url` 下载。
- `pdf_source` 为 `publisher-doi`（主要是 ACM DL：SOSP、SIGMOD、ASPLOS、EuroSys、SIGCOMM、MobiCom）时，`dl.acm.org` 会对自动化请求返回 `403`：
  - 若存在 `arxiv_id`，`research_cache.py fetch-pdf` 会自动跳过 `dl.acm.org` 改为下载 arXiv 预印本（分析时注意预印本与 camera-ready 正式版可能存在细微差异）。
  - 若既被 `403` 拦截又无 `arxiv_id`，脚本会以退出码 `2` 退出并打印官方页面 URL 与目标保存路径——**停止自动重试**，提示用户在浏览器中手动下载并保存到该路径。

### 4. 读取本地 PDF 开展整理与分析
PDF 保存到 `pdfs/{year}/{VENUE}/{slug}.pdf` 后，使用文件读取工具直接读取本地 PDF 进行精读、架构拆解、实验对比或综述整理。

---

## 维护与测试

- **增量补全摘要索引**（上游同步新数据后执行）：
  ```bash
  python3 research_cache.py fetch-abstracts
  python3 research_cache.py fetch-abstracts --title-budget 100
  ```
  已缓存摘要的论文会自动跳过；`--title-budget` 用于控制无 DOI/arXiv ID 论文（部分 USENIX / VLDB / MLSys）在 Semantic Scholar 的按标题查询预算，避免触发匿名限流。
- **运行单元测试**（修改 `csconf/` 代码时）：
  ```bash
  pytest
  ```
