# AutoLearning 本地运行说明（免 Docker）

本项目在此机器上采用 **WSL 里的 PostgreSQL 16 + Redis** 做持久化，后端用 **Python 3.11 venv**，
前端用 **Vite**。无需 Docker、无需管理员权限。

## 地址

| 服务 | 地址 |
|---|---|
| 前端 | http://localhost:5173 |
| 后端文档 | http://localhost:8000/docs |
| 健康检查 | http://localhost:8000/health |

登录：用自己注册的账号，或测试账号 `alice` / `alice123`。

## 首次准备（仅一次）

1. **初始化 WSL 数据库**（安装 Postgres+Redis、建库、安装保活脚本）：
   ```powershell
   wsl -d Ubuntu -u root bash "/mnt/d/Desktop/毕设项目以及资料/AutoLearning/deploy/wsl-db-setup.sh"
   ```
2. **后端依赖**（若 `.venv` 不存在）：用 `py -3.11` 建虚拟环境，按 `backend/requirements.txt` 安装（= 核心 `requirements-core.txt` + 可选重依赖；只装核心可用 `requirements-core.txt`，CI 即如此）。

## 日常启动 / 停止

```powershell
cd "D:\Desktop\毕设项目以及资料\AutoLearning"
powershell -ExecutionPolicy Bypass -File .\run-local.ps1   # 启动（三个窗口：数据库/后端/前端）
powershell -ExecutionPolicy Bypass -File .\stop-local.ps1  # 停止
```

`run-local.ps1` 会自动：准备 `backend/.env` 与 `alembic.ini`、等待数据库端口、启动并等待后端健康、再起前端。

## 配置（`backend/.env`）

- `REPOSITORY_BACKEND=postgres`：数据持久化到 WSL 的 PostgreSQL。
- `RAG_BACKEND=chroma`：Chroma 向量检索 + 本地 `BAAI/bge-small-zh-v1.5` embedding（512 维），叠加 BM25 + 交叉编码器 `BAAI/bge-reranker-base` 重排（89 个知识块）。模型首次使用会经 `hf-mirror.com` 下载（≈数百 MB），之后走本地缓存。
- `LLM_API_KEY`：DeepSeek 的 Key（`LLM_API_BASE=https://api.deepseek.com/v1`，模型 `deepseek-chat`）。
- `LANGGRAPH_CHECKPOINTER=auto`：postgres 后端下启用 **LangGraph Postgres checkpointer**（按 workflow_id 作为 thread_id 把每步状态快照写入 `checkpoints` 等表，可审计/可恢复；设为 `off` 关闭；不可用时自动降级）。

## 数据持久化

数据存于 WSL Ubuntu 的 `/var/lib/postgresql/16/main`，**重启电脑不丢**；重新运行 `run-local.ps1` 即可恢复。
首次启动后端会自动执行 Alembic 迁移并播种提示词模板。

## 资源管理增强（界面）

资源库「我的资源」支持：类型/状态/难度/排序/**学科·知识点**/关键字/**标签**/来源筛选、统计条、状态徽标、发布/归档、**重新生成→新版本**、版本历史、导出 MD/JSON/Word、删除，以及**勾选后批量发布/归档/删除/导出 ZIP**；卡片显示**标签**并可点「标签」编辑（后端 `PATCH ... tags`、`?tag=` 过滤、关键词**全文检索**覆盖标题/知识点/完整内容/标签）。
**资源来源管理**：导入文件先「解析预览」再确认入库（正文为解析文本，解析失败返回 400 并提示）；资源带 `source_type`（generated/upload）与 `source_origin`，支持 `?source=` 筛选、`stats.by_source` 与来源徽标；删除进入**回收站**（`GET /resources/library/trash`、`POST /resources/library/{id}/restore`、`DELETE /resources/library/{id}/permanent`），支持恢复/永久删除；生成记录显示失败原因并支持**重试/再次生成**（`POST /agent-workflows/{id}/rerun`，复用存储的生成参数，异步执行）。
**资源管理增强（P1）**：状态流转显式化（`draft→reviewing→published↔archived`，非法流转返回 400，卡片按状态显示「提交审核/发布/归档/重新发布」）；批量加标签（`POST /resources/library/batch` `action=add_tag, tag=`，前端批量工具栏标签输入）；质量分人工修正（`PATCH /resources/library/{id}` `quality_score` 0-1，详情弹层可编辑）；同批次归组（生成资源 `metadata.workflow_id`，`?workflow_id=` 筛选，卡片「同批次」按钮）。
**资源助手（智能体融入管理）**：`POST /resources/assistant`（`message` + `resource_ids`）按意图路由：搜索资源（全文 + jieba 分词回退 + **本地 embedding 语义检索**）、资源概览（统计/重复标题/低质量资源）、总结选中资源（LLM，带抽取式回退）、推荐标签（LLM，带关键词回退，可一键为资源加标签）、基于个人资源的问答（带《标题》引用，不编造）、**可执行操作建议**（如“归档草稿”“给低于 50% 的资源打标签「待复查」”，需 `POST /resources/assistant/confirm` 确认后执行）。前端资源库资源助手面板（多轮对话 + 快捷指令 + 建议确认 + 结果可点击），详情弹层「AI 总结」。
**资源派生 / 使用统计 / 分享 / 审计 / 告警**：`POST /resources/{id}/derive`（以源资源内容作为上下文派生 quiz/mindmap/document，metadata.derived_from）；`GET /resources/{id}/usage`（浏览/导出/派生计数 + 关联学习记录均分 + 题库题目数，详情/导出自动计数）；`POST|DELETE /resources/{id}/share` + 公开只读 `GET /resources/shared/{token}`（前端 `/share/:token` 页面）；操作审计 `GET /system/audit-logs`（upload/update/delete/restore/batch/derive/share 等，前端「操作日志」Tab）；健康告警 `GET /system/alerts`（LLM 熔断、Redis、Embedding 降级、错误率，系统知识库页顶部展示）；`GET /knowledge/sources` 统一来源总览（个人知识库文档 ↔ 资源导入关联）。前端另支持批量导入队列（多文件逐个上传、失败原因与重试）、批量操作撤销、移动端响应式样式。
前端数据层已接入 **TanStack Query**（`@tanstack/react-query`，全局 `QueryClient`；`CoursePage`、`SystemKnowledgePage` 已迁移为 `useQuery` + `invalidateQueries`）。

## 评测与质量

- **RAG 检索评测**（Hit@K / MRR / nDCG；25 条查询含改写难例；当前 Hit@1=0.92、Hit@3=0.96、Hit@5=0.96、MRR@5=0.94、nDCG@5=0.945）：
  ```powershell
  cd backend
  $env:HF_HUB_OFFLINE="1"
  .\.venv\Scripts\python.exe -m app.ops.eval_rag
  ```
- **测试/覆盖率**：`pytest -q --cov=app`（当前共收集 **98** 个测试；总覆盖率约 41%）。
- **FSRS 间隔复习**：练习页「复习计划」Tab。`GET /api/v1/reviews/due`（到期卡片 + 薄弱知识点新卡片）、`POST /api/v1/reviews/rate`（1重来/2困难/3良好/4简单，按 FSRS 排下次复习）、`GET /api/v1/reviews/summary`（待复习/新卡片/稳定度/即将到期）。卡片状态通过仓储持久化（Postgres 存 profile_event `review_card`）。
- **数字人视频降级**：`dh_video_fallback` 复用 `video_pipeline_service` 的课件幻灯片渲染 / 本地 Piper TTS / ffmpeg 拼接，并叠加头像角标与缩略图（不再走网络图片生成）。
- **生成记录与 Checkpoint 审计**：`GET /api/v1/agent-workflows` 列出我的工作流（状态/任务数/知识点/时间）；`GET /api/v1/agent-workflows/{id}/checkpoints` 返回每步状态快照摘要（step / intent / completed_steps / errors / next，启用 Postgres checkpointer 时）。前端资源库「生成记录」Tab 可查看并点「查看快照」。
- **Lint**：`ruff check`（配置见 `backend/ruff.toml`，pre-commit 见 `.pre-commit-config.yaml`）。
- **LLM 缓存与指标**：相同参数/提示词命中内存 TTL 缓存（`LLM_CACHE_TTL_SECONDS`、`LLM_CACHE_MAX_ENTRIES`，0 表示关闭）；调用指标见 `GET /api/v1/system/llm-metrics`（requests / errors / cache_hits / cache_misses / latency；`recent_calls` 为最近调用追踪：时间/模型/耗时/是否命中缓存/prompt 预览）。

## 已知限制

- 已安装 `manim`（教学动画，配合 `C:\ffmpeg\bin`）、`docling`（文档解析）、`chromadb`（向量检索）+ `sentence-transformers`。视频渲染已实测出 MP4；向量检索使用本地 BGE 模型。
- `docling` 实际解析文档时首次仍需下载其版面模型（走 `hf-mirror.com`）。
- `/learning/start` 走意图路由：说"规划学习路径"会只出路径；要生成资源请用资源类入口
  （如 `/agents/resources/*`）或明确的资源生成意图。
