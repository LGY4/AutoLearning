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
2. **后端依赖**（若 `.venv` 不存在）：用 `py -3.11` 建虚拟环境并按 `backend/requirements.txt` 安装。

## 日常启动 / 停止

```powershell
cd "D:\Desktop\毕设项目以及资料\AutoLearning"
powershell -ExecutionPolicy Bypass -File .\run-local.ps1   # 启动（三个窗口：数据库/后端/前端）
powershell -ExecutionPolicy Bypass -File .\stop-local.ps1  # 停止
```

`run-local.ps1` 会自动：准备 `backend/.env` 与 `alembic.ini`、等待数据库端口、启动并等待后端健康、再起前端。

## 配置（`backend/.env`）

- `REPOSITORY_BACKEND=postgres`：数据持久化到 WSL 的 PostgreSQL。
- `RAG_BACKEND=memory`：知识库用内存关键词检索（89 个知识块），免装 Chroma/embedding 模型。
- `LLM_API_KEY`：DeepSeek 的 Key（`LLM_API_BASE=https://api.deepseek.com/v1`，模型 `deepseek-chat`）。

## 数据持久化

数据存于 WSL Ubuntu 的 `/var/lib/postgresql/16/main`，**重启电脑不丢**；重新运行 `run-local.ps1` 即可恢复。
首次启动后端会自动执行 Alembic 迁移并播种提示词模板。

## 已知限制

- 为控制体积，未安装 `manim`（教学动画）、`docling`（文档上传解析）、`chromadb`（向量检索）。
  相关功能是懒加载 + 优雅降级，缺少时不会影响主体功能。
- `/learning/start` 走意图路由：说"规划学习路径"会只出路径；要生成资源请用资源类入口
  （如 `/agents/resources/*`）或明确的资源生成意图。
