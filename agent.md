# Agent Research Guide (`csconf-papers`)

本文件记录了 AI Agent（如 `agy`）基于本仓库开展论文检索、筛选与深度分析时的标准工作流与缓存规范。

## 1. 目录与数据约定

| 路径 | 用途 | 是否进 Git |
|---|---|---|
| `data/{year}/{VENUE}.json` | 会议录用论文元数据（标题、作者、`doi`、`url`、`pdf_url`、`pdf_source`、`arxiv_id`） | 是（上游同步） |
| `data/index.json` | 各会议 JSON 文件清单、`paper_count` 与 `sha256` | 是（上游同步） |
| `papers/{year}/{VENUE}.md` | 人类可读的论文列表 | 是（上游同步） |
| `cache/abstracts.json` | 本地论文摘要索引（由 `research_cache.py` 生成与增量更新） | 否（`.gitignore`） |
| `pdfs/{year}/{VENUE}/{slug}.pdf` | 按需下载的本地 PDF 缓存 | 否（`.gitignore`） |
| `research_cache.py` | 零第三方依赖的本地缓存工具（摘要索引、离线检索、按需下 PDF） | 是 |

---

## 2. 核心原则

1. **先离线筛选，再按需下载**：严禁全量批量下载所有论文 PDF（既浪费空间，也会触发 USENIX 限流与 ACM 403 封禁）。
2. **摘要优先**：做方向调研、相关性筛选、横向盘点时，优先使用 `cache/abstracts.json` 与 `data/*/*.json`，无需碰外网。
3. **PDF 本地缓存复用**：精读或深度分析论文时，先将目标论文下载到 `pdfs/`，再用本地文件读取工具直接阅读该 PDF，避免重复网络请求。
4. **保持与上游同步无冲突**：研究产生的摘要索引和 PDF 一律放在 `cache/` 与 `pdfs/`，不要修改 `data/` 下的文件。

---

## 3. 标准研究工作流

### 第一步：查看本地缓存状态
```bash
python3 research_cache.py status
```

### 第二步：离线检索论文与摘要
使用 `search` 子命令按关键词、会议、年份或作者筛选论文（不发起任何网络请求）：
```bash
python3 research_cache.py search "kv cache" --limit 20
python3 research_cache.py search "file system" --venue OSDI --year 2026
python3 research_cache.py search --author "Matei Zaharia"
```
输出中会显示：
- `key`（论文唯一索引键，如 `2026/OSDI/1a2b3c4d5e6f`）
- `pdf` 状态（`CACHED` 表示本地已有 PDF；否则显示 `pdf_source` 类型）
- `arxiv`（是否有对应的预印本 `arxiv_id`）
- `abstract` 摘要内容

### 第三步：按需下载目标论文 PDF
确定要精读的论文后，使用 `fetch-pdf` 下载到本地 `pdfs/{year}/{VENUE}/{slug}.pdf`：
```bash
python3 research_cache.py fetch-pdf "DeLFS: A Decentralized Log-Structured" --venue OSDI --year 2026
```
如果匹配到多篇，可加上 `--first` 或使用更精确的标题关键词 / `key`。

**下载策略与异常处理（重要）**：
- `pdf_source` 为 `source`（如 PVLDB）、`arxiv-derived`、`usenix-derived` 时，脚本会直接从 `pdf_url` 下载。
- `pdf_source` 为 `publisher-doi`（主要是 ACM DL：SOSP、SIGMOD、ASPLOS、EuroSys、SIGCOMM、MobiCom）时，`dl.acm.org` 会对自动化请求返回 `403`：
  - 若该论文存在 `arxiv_id`，`research_cache.py fetch-pdf` 会自动跳过 `dl.acm.org`，改为从 `https://arxiv.org/pdf/{arxiv_id}.pdf` 下载预印本（分析时需注意预印本可能与 camera-ready 正式版存在细微差异）。
  - 若既被 `403` 拦截又没有 `arxiv_id`，脚本会退出码 `2` 并打印官方页面 URL 与目标保存路径——此时 **停止自动重试**，提示用户在浏览器中手动下载并保存到该路径即可。

### 第四步：读取本地 PDF 开展分析
PDF 保存到 `pdfs/{year}/{VENUE}/{slug}.pdf` 后，直接使用文件读取工具（如 `read_file`）读取该 PDF 进行精读、架构拆解、实验对比或综述整理。

---

## 4. 维护与增量更新摘要索引

当通过 `upstream` 同步了新的会议数据，或需要补充缺失摘要时：

1. **快速批量补全（按 DOI / arXiv ID，仅需数次批量请求）**：
   ```bash
   python3 research_cache.py fetch-abstracts
   ```
   已缓存摘要的论文会自动跳过，仅对新增或尚未获取摘要的论文发起请求。

2. **为无 DOI / arXiv ID 的论文（如部分 USENIX / VLDB / MLSys）按标题增量补全摘要**：
   ```bash
   python3 research_cache.py fetch-abstracts --title-budget 100
   ```
   每次控制请求预算（如 `100`），避免触发 Semantic Scholar 匿名限流。
