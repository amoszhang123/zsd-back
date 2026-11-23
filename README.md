# factory

A FastAPI web API project.

## Quick Start

```bash
# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -e ".[dev]"

# Run the server
uvicorn app.main:app --reload

# Run tests
pytest
```

## 文档

| 文档 | 内容 |
|---|---|
| [docs/运维手册.md](docs/运维手册.md) | **日常 90% 的操作在这里**：部署、数据库账号、备份、证书、故障排查 |
| [docs/db-restore.md](docs/db-restore.md) | 数据误删了怎么救（binlog 精确回滚 / 备份导回 / 整库恢复） |

上线相关的几条硬规矩（详见运维手册）：

- 加字段必须能被 `app/database.py::ensure_schema()` 覆盖 —— 没有迁移环节，漏了就是全站 500
- 改 `.env` 后要 `docker compose up -d`，`restart` 不重读 env_file
- `WEB_USERS` 里密码哈希的 `$` 要写成 `$$`，否则被 docker compose 当变量替换，登录会一直失败
- 前端 `dist.tar.gz` 要一起提交，`dist/` 被 gitignore

## Project Structure

```
factory/
├── app/
│   ├── main.py          # FastAPI application entry point
│   ├── config.py         # Settings & configuration
│   ├── routers/          # API route handlers
│   ├── models/           # Data models
│   └── schemas/          # Pydantic request/response schemas
├── tests/                # Test suite
├── pyproject.toml        # Project metadata & build config
└── requirements.txt      # Pinned dependencies
```
