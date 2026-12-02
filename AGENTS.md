# AGENTS.md — 服务端接手说明

## 技术边界

- 提供 REST API、菜品图片静态访问，并在根路径托管预先构建好的顾客端 Web 产物；不做登录鉴权、星星余额账本、预约、推送、WebSocket。
- “星星”是计价单位，整数 1-5；订单保存价格快照，后续改价不影响历史订单。
- 使用 Python 标准库 `sqlite3`，不引入 ORM、数据库迁移框架；表结构变更直接修改 `app/db.py` 的 `SCHEMA`。
- 客户端通过定时轮询刷新，服务端不做 SSE / WebSocket。

## 代码结构

| 文件 | 职责 |
| --- | --- |
| `app/db.py` | 数据目录、数据库连接、建表、内置菜品种子数据 |
| `app/main.py` | Pydantic 请求模型、业务校验、路由、图片保存、顾客端 Web 静态托管、请求日志中间件 |
| `app/logging.py` | 日志目录、格式和 RotatingFileHandler 轮转配置 |
| `scripts/check_api.py` | 通过 FastAPI TestClient 跑主流程冒烟测试 |
| `scripts/resize_seed_images.py` | 维护种子菜品图尺寸时使用，不是运行依赖 |

## 必须保持的行为合同

1. `price_stars` 必须在 1-5 之间；`name` 长度 1-30；图片仅支持 JPG / PNG / WebP，最大 5MB。
2. 已下架菜品不能进入新订单；下单时服务端必须重新读取菜品状态和价格，不能信任前端传来的价格。
3. 订单状态只有 `pending`（待出菜）和 `done`（已完成）。
4. 订单明细以快照 JSON 保存：菜名、图片路径、单价、数量、小计；不保存菜品实时外键。
5. 上传文件名使用 UUID，禁止把用户可控文件名直接拼进磁盘路径。
6. API 返回的图片路径是 `/uploads/...` 相对路径；服务端不拼完整 URL。
7. CORS 当前为家庭局域网放开 `*`；不要在这个项目里加入账号、Token 或复杂权限。

## 改动注意

- 新增 Python 依赖必须写入 `requirements.txt`。
- 不要把 `data/`、`logs/`、`.venv/`、`__pycache__/` 提交进 Git（`.gitignore` 已配置）。
- 修改菜品或订单字段时，同步检查 `customer/lib/api.dart` 和 `chef/lib/api.dart` 的 JSON 映射。
- 新增关键业务异常时用 `logging.getLogger("app")` 记录；请求方法、路径、状态码和耗时已由中间件统一记录。
- API 路由必须保持在 `/api` 下，上传图片保持在 `/uploads`；根路径留给顾客端 Web 静态产物。
- 顾客端 UI 改动后要重新执行 `customer` 目录下的 `flutter build web`；后端只托管构建产物，不监听顾客端源码变化。
- 提交前至少跑通 `scripts/check_api.py`，并确认 `logs/backend.log` 能正常写入。
