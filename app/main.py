"""星星厨房服务端：账户、星星账、菜品、订单与星星申请的 REST API。

约定：
- 图片统一存 data/uploads，API 只返回以 /uploads/ 开头的相对路径，前端拼 BASE_URL。
- 账户固定两条：厨师（张燕枭）与客户（张晶），余额是 accounts.stars。
- 下单立即扣客户星星，取消原额退回；厨师完成订单进账 = 订单总星数。
- 星星申请每条固定 1 颗，厨师同意时厨师 -1、客户 +1，同一事务内完成。
- 轮询刷新：两端定时拉接口，不做推送。
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db
from .logging import get_client_logger, setup_logging

app = FastAPI(title="星星厨房 API", version="2.0.0")

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_WEB_DIR = BACKEND_DIR.parent / "customer" / "build" / "web"
WEB_DIR = Path(os.getenv("ORDERMENU_WEB_DIR", str(DEFAULT_WEB_DIR)))

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ALLOWED_IMAGE_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
MAX_IMAGE_BYTES = 5 * 1024 * 1024

ORDER_FLOW: dict[str, set[str]] = {
    "pending": {"accepted", "cancelled"},
    "accepted": {"done", "cancelled"},
    "done": set(),
    "cancelled": set(),
}

STATUS_LABELS = {
    "pending": "未接单",
    "accepted": "进行中",
    "done": "已完成",
    "cancelled": "已取消",
}


@app.on_event("startup")
def startup() -> None:
    log_file = setup_logging()
    db.init_db()
    logging.getLogger("app").info("后端启动完成，日志文件: %s", log_file)


@app.middleware("http")
async def log_requests(request, call_next):
    logger = logging.getLogger("app")
    start = time.perf_counter()
    logger.info("--> %s %s", request.method, request.url.path)
    try:
        response = await call_next(request)
        elapsed = (time.perf_counter() - start) * 1000
        logger.info(
            "<-- %s %s %s %.1fms",
            request.method,
            request.url.path,
            response.status_code,
            elapsed,
        )
        return response
    except Exception:
        logger.exception("未处理异常: %s %s", request.method, request.url.path)
        raise


# ---------- 响应模型 ----------


class AccountOut(BaseModel):
    id: int
    role: str
    name: str
    stars: int


class DishOut(BaseModel):
    id: int
    name: str
    image_url: str
    price_stars: int
    available: bool
    created_at: str


class OrderItem(BaseModel):
    dish_id: int
    name: str
    image_url: str
    price_stars: int
    qty: int
    subtotal_stars: int


class OrderOut(BaseModel):
    id: int
    customer_id: int
    created_at: str
    status: str
    total_stars: int
    items: list[OrderItem]
    accepted_at: Optional[str] = None
    done_at: Optional[str] = None


class StarRequestOut(BaseModel):
    id: int
    account_id: int
    amount: int
    status: str
    created_at: str
    decided_at: Optional[str] = None


class DishUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=30)
    price_stars: Optional[int] = Field(None, ge=1, le=5)
    available: Optional[bool] = None


class OrderStatusUpdate(BaseModel):
    status: str = Field(pattern="^(pending|accepted|done|cancelled)$")


class OrderLineIn(BaseModel):
    dish_id: int
    qty: int = Field(ge=1, le=10)


class OrderCreate(BaseModel):
    items: list[OrderLineIn] = Field(min_length=1)


class StarDecision(BaseModel):
    action: str = Field(pattern="^(approve|reject)$")


# ---------- 工具 ----------


def row_to_account(row: sqlite3.Row) -> AccountOut:
    return AccountOut(
        id=row["id"], role=row["role"], name=row["name"], stars=row["stars"]
    )


def row_to_dish(row: sqlite3.Row) -> DishOut:
    return DishOut(
        id=row["id"],
        name=row["name"],
        image_url=row["image_url"],
        price_stars=row["price_stars"],
        available=bool(row["available"]),
        created_at=row["created_at"],
    )


def row_to_order(row: sqlite3.Row) -> OrderOut:
    items = [OrderItem(**item) for item in json.loads(row["items"])]
    return OrderOut(
        id=row["id"],
        customer_id=row["customer_id"],
        created_at=row["created_at"],
        status=row["status"],
        total_stars=row["total_stars"],
        items=items,
        accepted_at=row["accepted_at"],
        done_at=row["done_at"],
    )


def row_to_request(row: sqlite3.Row) -> StarRequestOut:
    return StarRequestOut(
        id=row["id"],
        account_id=row["account_id"],
        amount=row["amount"],
        status=row["status"],
        created_at=row["created_at"],
        decided_at=row["decided_at"],
    )


def get_account(conn: sqlite3.Connection, role: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM accounts WHERE role = ?", (role,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="账户不存在")
    return row


def save_image(upload: UploadFile) -> str:
    content_type = upload.content_type or ""
    ext = ALLOWED_IMAGE_TYPES.get(content_type)
    if ext is None:
        raise HTTPException(status_code=400, detail="图片仅支持 JPG / PNG / WebP")
    data = upload.file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="图片不能超过 5MB")
    if not data:
        raise HTTPException(status_code=400, detail="图片不能为空")
    filename = f"{uuid.uuid4().hex}{ext}"
    (db.UPLOAD_DIR / filename).write_bytes(data)
    return f"/uploads/{filename}"


# ---------- 账户 ----------


@app.get("/api/accounts", response_model=list[AccountOut])
def list_accounts() -> list[AccountOut]:
    conn = db.get_conn()
    try:
        rows = conn.execute("SELECT * FROM accounts ORDER BY id ASC").fetchall()
        return [row_to_account(r) for r in rows]
    finally:
        conn.close()


@app.get("/api/accounts/{role}", response_model=AccountOut)
def get_account_by_role(role: str) -> AccountOut:
    if role not in ("chef", "customer"):
        raise HTTPException(status_code=400, detail="role 仅支持 chef / customer")
    conn = db.get_conn()
    try:
        return row_to_account(get_account(conn, role))
    finally:
        conn.close()


# ---------- 菜品 ----------


@app.get("/api/menu", response_model=list[DishOut])
def list_dishes(available_only: bool = False) -> list[DishOut]:
    conn = db.get_conn()
    try:
        sql = "SELECT * FROM dishes"
        if available_only:
            sql += " WHERE available = 1"
        sql += " ORDER BY available DESC, created_at ASC, id ASC"
        rows = conn.execute(sql).fetchall()
        return [row_to_dish(r) for r in rows]
    finally:
        conn.close()


@app.post("/api/dishes", response_model=DishOut, status_code=201)
def create_dish(
    name: str = Form(..., min_length=1, max_length=30),
    price_stars: int = Form(..., ge=1, le=5),
    image: UploadFile = File(...),
) -> DishOut:
    image_url = save_image(image)
    conn = db.get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO dishes (name, image_url, price_stars, available, created_at)"
            " VALUES (?, ?, ?, 1, ?)",
            (name.strip(), image_url, price_stars, db.now_iso()),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM dishes WHERE id = ?", (cur.lastrowid,)).fetchone()
        return row_to_dish(row)
    finally:
        conn.close()


@app.patch("/api/dishes/{dish_id}", response_model=DishOut)
def update_dish(dish_id: int, payload: DishUpdate) -> DishOut:
    fields: list[str] = []
    values: list[object] = []
    if payload.name is not None:
        fields.append("name = ?")
        values.append(payload.name.strip())
    if payload.price_stars is not None:
        fields.append("price_stars = ?")
        values.append(payload.price_stars)
    if payload.available is not None:
        fields.append("available = ?")
        values.append(int(payload.available))
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    values.append(dish_id)

    conn = db.get_conn()
    try:
        cur = conn.execute(f"UPDATE dishes SET {', '.join(fields)} WHERE id = ?", values)
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="菜品不存在")
        row = conn.execute("SELECT * FROM dishes WHERE id = ?", (dish_id,)).fetchone()
        return row_to_dish(row)
    finally:
        conn.close()


@app.delete("/api/dishes/{dish_id}", status_code=204)
def delete_dish(dish_id: int) -> None:
    conn = db.get_conn()
    try:
        row = conn.execute("SELECT * FROM dishes WHERE id = ?", (dish_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="菜品不存在")
        conn.execute("DELETE FROM dishes WHERE id = ?", (dish_id,))
        conn.commit()
        still_used = conn.execute(
            "SELECT COUNT(*) AS n FROM dishes WHERE image_url = ?", (row["image_url"],)
        ).fetchone()["n"]
    finally:
        conn.close()

    if still_used == 0 and str(row["image_url"]).startswith("/uploads/"):
        path = (db.UPLOAD_DIR / Path(row["image_url"]).name).resolve()
        if str(path).startswith(str(db.UPLOAD_DIR.resolve())) and path.exists():
            path.unlink()


# ---------- 订单 ----------


@app.post("/api/orders", response_model=OrderOut, status_code=201)
def create_order(payload: OrderCreate) -> OrderOut:
    seen: dict[int, int] = {}
    for line in payload.items:
        seen[line.dish_id] = seen.get(line.dish_id, 0) + line.qty

    conn = db.get_conn()
    try:
        items_out: list[OrderItem] = []
        total = 0
        for dish_id, qty in seen.items():
            row = conn.execute(
                "SELECT * FROM dishes WHERE id = ?", (dish_id,)
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=400, detail=f"菜品 {dish_id} 不存在")
            if not row["available"]:
                raise HTTPException(status_code=400, detail=f"{row['name']} 已下架")
            subtotal = row["price_stars"] * qty
            total += subtotal
            items_out.append(
                OrderItem(
                    dish_id=row["id"],
                    name=row["name"],
                    image_url=row["image_url"],
                    price_stars=row["price_stars"],
                    qty=qty,
                    subtotal_stars=subtotal,
                )
            )

        customer = get_account(conn, "customer")
        paid = db.change_stars(conn, customer["id"], -total)
        if not paid:
            conn.rollback()
            raise HTTPException(
                status_code=400,
                detail=f"星星不够啦，这单要 {total} 颗，你只有 {customer['stars']} 颗",
            )

        cur = conn.execute(
            "INSERT INTO orders (customer_id, created_at, status, total_stars, items)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                customer["id"],
                db.now_iso(),
                "pending",
                total,
                json.dumps([i.model_dump() for i in items_out], ensure_ascii=False),
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (cur.lastrowid,)).fetchone()
        return row_to_order(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.get("/api/orders", response_model=list[OrderOut])
def list_orders(status: Optional[str] = None) -> list[OrderOut]:
    if status and status not in db.ORDER_STATUSES:
        raise HTTPException(
            status_code=400,
            detail="status 仅支持 pending / accepted / done / cancelled",
        )
    conn = db.get_conn()
    try:
        sql = "SELECT * FROM orders"
        params: list[object] = []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC, id DESC"
        rows = conn.execute(sql, params).fetchall()
        return [row_to_order(r) for r in rows]
    finally:
        conn.close()


@app.patch("/api/orders/{order_id}/status", response_model=OrderOut)
def update_order_status(order_id: int, payload: OrderStatusUpdate) -> OrderOut:
    conn = db.get_conn()
    try:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="订单不存在")
        if payload.status not in ORDER_FLOW[row["status"]]:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{STATUS_LABELS[row['status']]}的订单不能改成"
                    f"{STATUS_LABELS[payload.status]}"
                ),
            )

        if payload.status == "done":
            chef = get_account(conn, "chef")
            db.change_stars(conn, chef["id"], row["total_stars"])
        elif payload.status == "cancelled":
            customer = get_account(conn, "customer")
            db.change_stars(conn, customer["id"], row["total_stars"])

        stamp = db.now_iso()
        if payload.status == "accepted":
            # 只在第一次接单时记时间，重复接单不覆盖。
            conn.execute(
                "UPDATE orders SET status = ?, accepted_at = COALESCE(accepted_at, ?)"
                " WHERE id = ?",
                (payload.status, stamp, order_id),
            )
        elif payload.status == "done":
            # 完成时补 done_at；万一老数据缺 accepted_at 也一并补上。
            conn.execute(
                "UPDATE orders SET status = ?, accepted_at = COALESCE(accepted_at, ?),"
                " done_at = ? WHERE id = ?",
                (payload.status, stamp, stamp, order_id),
            )
        else:
            conn.execute(
                "UPDATE orders SET status = ? WHERE id = ?",
                (payload.status, order_id),
            )
        conn.commit()
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return row_to_order(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------- 星星申请 ----------


@app.post("/api/star-requests", response_model=StarRequestOut, status_code=201)
def create_star_request() -> StarRequestOut:
    conn = db.get_conn()
    try:
        customer = get_account(conn, "customer")
        cur = conn.execute(
            "INSERT INTO star_requests (account_id, amount, status, created_at)"
            " VALUES (?, 1, 'pending', ?)",
            (customer["id"], db.now_iso()),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM star_requests WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return row_to_request(row)
    finally:
        conn.close()


@app.get("/api/star-requests", response_model=list[StarRequestOut])
def list_star_requests(
    role: str = "chef", status: Optional[str] = None
) -> list[StarRequestOut]:
    if role not in ("chef", "customer"):
        raise HTTPException(status_code=400, detail="role 仅支持 chef / customer")
    if status and status not in db.REQUEST_STATUSES:
        raise HTTPException(
            status_code=400, detail="status 仅支持 pending / approved / rejected"
        )
    conn = db.get_conn()
    try:
        sql = "SELECT * FROM star_requests"
        params: list[object] = []
        if role == "customer":
            customer = get_account(conn, "customer")
            sql += " WHERE account_id = ?"
            params.append(customer["id"])
        if status:
            sql += (" AND " if params else " WHERE ") + "status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC, id DESC"
        rows = conn.execute(sql, params).fetchall()
        return [row_to_request(r) for r in rows]
    finally:
        conn.close()


@app.post("/api/star-requests/{request_id}/decision", response_model=StarRequestOut)
def decide_star_request(request_id: int, payload: StarDecision) -> StarRequestOut:
    conn = db.get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM star_requests WHERE id = ?", (request_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="申请不存在")
        if row["status"] != "pending":
            raise HTTPException(status_code=400, detail="这条申请已经处理过了")

        if payload.action == "approve":
            chef = get_account(conn, "chef")
            paid = db.change_stars(conn, chef["id"], -row["amount"])
            if not paid:
                conn.rollback()
                raise HTTPException(
                    status_code=400, detail="你的星星不够，先完成几单再来批"
                )
            db.change_stars(conn, row["account_id"], row["amount"])

        status = "approved" if payload.action == "approve" else "rejected"
        conn.execute(
            "UPDATE star_requests SET status = ?, decided_at = ? WHERE id = ?",
            (status, db.now_iso(), request_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM star_requests WHERE id = ?", (request_id,)
        ).fetchone()
        return row_to_request(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------- 静态资源 ----------


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


class ClientLogIn(BaseModel):
    """浏览器端（客户端网页）批量上报的运行日志。"""

    source: str = Field(default="customer-web", max_length=32)
    lines: list[str] = Field(default_factory=list, max_length=200)


@app.post("/api/client-logs", status_code=204)
def client_logs(payload: ClientLogIn) -> Response:
    """把客户端网页日志落到 backend/logs/customer-web.log，方便排查。"""
    target = get_client_logger()
    for line in payload.lines:
        clean = line.replace("\n", " ").strip()
        if clean:
            target.info("[%s] %s", payload.source, clean[:2000])
    return Response(status_code=204)


@app.get("/uploads/{filename}")
def serve_upload(filename: str) -> FileResponse:
    path = (db.UPLOAD_DIR / filename).resolve()
    if not str(path).startswith(str(db.UPLOAD_DIR.resolve())) or not path.exists():
        raise HTTPException(status_code=404, detail="图片不存在")
    return FileResponse(path)


# ---------- 顾客端 Web 静态产物 ----------

WEB_INDEX = WEB_DIR / "index.html"

if WEB_INDEX.exists():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="customer-web")
    logging.getLogger("app").info("顾客端 Web 静态目录: %s", WEB_DIR)
else:
    @app.get("/")
    def web_not_built() -> HTMLResponse:
        return HTMLResponse(
            """
            <h1>点菜客户端尚未构建</h1>
            <p>先在 customer 目录执行：<code>flutter build web --dart-define=BASE_URL=http://192.168.5.2:8000</code></p>
            <p>构建完成后重启后端，再访问根路径。</p>
            """,
            status_code=200,
        )
