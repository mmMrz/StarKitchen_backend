# 星星厨房 · 服务端

家庭内部点菜系统的数据与 API 服务。技术栈：Python 3.13、FastAPI、SQLite（标准库 `sqlite3`），不依赖外部数据库。

## 提供的能力

- 菜品：列表、新增、上下架；定价单位为王者星星，范围 1-5。
- 订单：提交、列表查询、标记出菜完成。
- 菜品图片：multipart 上传，保存到 `data/uploads`。
- 首次启动自动写入内置菜品：红烧牛肉 3★、番茄炖牛腩 4★、炒白菜 1★。

## 启动方式（Windows PowerShell）

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

`--host 0.0.0.0` 表示监听局域网。手机或另一台电脑访问时，使用运行服务端电脑的局域网 IP，例如 `http://192.168.1.10:8000`。

运行日志自动写入 `logs/backend.log`，单文件 2MB 轮转、保留 5 份；请求方法、路径、响应状态码、耗时和未处理异常都会记录。`logs/` 不进 Git。

根路径 `/` 托管顾客端 Web 静态产物，默认目录是 `../customer/build/web`；也可以用环境变量 `ORDERMENU_WEB_DIR` 指向其他静态目录。目录里没有 `index.html` 时，根路径返回“点菜客户端尚未构建”的提示；API 仍在 `/api`，图片仍在 `/uploads`。

## API 一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/menu?available_only=0\|1` | 菜品列表；`available_only=1` 只返回上架菜品 |
| POST | `/api/dishes` | 新增菜品，`multipart/form-data`：`name`、`price_stars`（1-5）、`image` |
| PATCH | `/api/dishes/{dish_id}` | 更新菜品，JSON：`name?`、`price_stars?`、`available?` |
| POST | `/api/orders` | 下单，JSON：`items: [{ dish_id, qty }]` |
| GET | `/api/orders?status=pending\|done` | 订单列表，按时间倒序 |
| PATCH | `/api/orders/{order_id}/status` | 更新订单状态，JSON：`status`（`pending` / `done`） |
| GET | `/api/health` | 健康检查 |

图片接口只返回 `/uploads/...` 相对路径，前端再拼接服务端根地址。

## 目录与数据

- `app/db.py`：路径、SQLite 建表、首次种子数据。
- `app/main.py`：请求模型、路由、图片保存、静态图片访问、请求日志中间件。
- `app/logging.py`：日志目录、文件轮转和格式配置。
- `seed-images/`：内置菜品原图；首次启动复制到 `data/uploads`。
- `data/dishes.db`：SQLite 数据库（运行时生成，不进 Git）。
- `data/uploads/`：上传的菜品图片（运行时生成，不进 Git）。
- `logs/backend.log`：运行日志（运行时生成，不进 Git）。

## 冒烟测试

```powershell
cd backend
.venv\Scripts\python.exe -m pip install httpx
$env:PYTHONPATH='.'
.venv\Scripts\python.exe scripts\check_api.py
```

脚本会跑通：健康检查、读取菜单、下单、下架后拦截下单、恢复上架、上传新增菜品、订单标记完成。
