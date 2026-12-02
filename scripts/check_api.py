r"""最小冒烟测试：通过 FastAPI TestClient 跑通账户、星账、订单与星星申请主流程。

运行（在 backend 目录下）：
    .venv/Scripts/python.exe -m pip install httpx
    .venv/Scripts/python.exe scripts/check_api.py

测试使用临时数据目录（ORDERMENU_DATA_DIR），不会污染 backend/data 里的真实数据。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["ORDERMENU_DATA_DIR"] = tempfile.mkdtemp(prefix="starkitchen-smoke-")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def stars(client: TestClient, role: str) -> int:
    return client.get(f"/api/accounts/{role}").json()["stars"]


def main() -> None:
    with TestClient(app) as client:
        assert client.get("/api/health").json()["status"] == "ok"

        chef = client.get("/api/accounts/chef").json()
        customer = client.get("/api/accounts/customer").json()
        assert (chef["name"], chef["stars"]) == ("张燕枭", 0), chef
        assert (customer["name"], customer["stars"]) == ("张晶", 20), customer

        menu = client.get("/api/menu").json()
        assert len(menu) >= 3, "种子菜品不应为空"
        dish = menu[0]
        price = dish["price_stars"]

        # 下单：客户立即扣星，订单进入未接单
        base_customer = customer["stars"]
        resp = client.post(
            "/api/orders", json={"items": [{"dish_id": dish["id"], "qty": 2}]}
        )
        assert resp.status_code == 201, resp.text
        order = resp.json()
        assert order["status"] == "pending"
        assert order["customer_id"] == customer["id"]
        assert order["total_stars"] == price * 2
        assert order["accepted_at"] is None and order["done_at"] is None, order
        assert stars(client, "customer") == base_customer - price * 2

        # 未接单不能直接完成，也不能重复接单
        bad = client.patch(
            f"/api/orders/{order['id']}/status", json={"status": "done"}
        )
        assert bad.status_code == 400, bad.text

        accepted = client.patch(
            f"/api/orders/{order['id']}/status", json={"status": "accepted"}
        )
        assert accepted.status_code == 200 and accepted.json()["status"] == "accepted"
        accepted_at = accepted.json()["accepted_at"]
        assert accepted_at and accepted.json()["done_at"] is None, accepted.json()

        done = client.patch(
            f"/api/orders/{order['id']}/status", json={"status": "done"}
        )
        assert done.status_code == 200, done.text
        assert done.json()["status"] == "done"
        assert done.json()["accepted_at"] == accepted_at, "接单时间不应被覆盖"
        assert done.json()["done_at"], "完成必须落 done_at"
        assert stars(client, "chef") == order["total_stars"], "完成订单厨师进账=订单星数"

        # 已完成不能再取消
        again = client.patch(
            f"/api/orders/{order['id']}/status", json={"status": "cancelled"}
        )
        assert again.status_code == 400

        # 取消退星
        second = client.post(
            "/api/orders", json={"items": [{"dish_id": dish["id"], "qty": 1}]}
        ).json()
        after_pay = stars(client, "customer")
        cancel = client.patch(
            f"/api/orders/{second['id']}/status", json={"status": "cancelled"}
        )
        assert cancel.status_code == 200, cancel.text
        assert stars(client, "customer") == after_pay + second["total_stars"]

        # 余额不足下单被拦
        broke = client.post(
            "/api/orders",
            json={"items": [{"dish_id": dish["id"], "qty": 10}]},
        )
        assert broke.status_code == 400
        assert "星星不够" in broke.json()["detail"]

        # 下架后不允许再下单
        client.patch(f"/api/dishes/{dish['id']}", json={"available": False})
        blocked = client.post(
            "/api/orders", json={"items": [{"dish_id": dish["id"], "qty": 1}]}
        )
        assert blocked.status_code == 400
        client.patch(f"/api/dishes/{dish['id']}", json={"available": True})

        # 星星申请：同意后厨师 -1、客户 +1
        chef_before = stars(client, "chef")
        customer_before = stars(client, "customer")
        request = client.post("/api/star-requests").json()
        assert request["status"] == "pending" and request["amount"] == 1

        approved = client.post(
            f"/api/star-requests/{request['id']}/decision", json={"action": "approve"}
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"
        assert stars(client, "chef") == chef_before - 1
        assert stars(client, "customer") == customer_before + 1

        repeat = client.post(
            f"/api/star-requests/{request['id']}/decision", json={"action": "approve"}
        )
        assert repeat.status_code == 400

        # 拒绝不动余额
        rejected = client.post("/api/star-requests").json()
        before = (stars(client, "chef"), stars(client, "customer"))
        no = client.post(
            f"/api/star-requests/{rejected['id']}/decision", json={"action": "reject"}
        )
        assert no.status_code == 200 and no.json()["status"] == "rejected"
        assert (stars(client, "chef"), stars(client, "customer")) == before

        pending = client.get("/api/star-requests?role=chef&status=pending").json()
        assert pending == []

        # 加菜后删除
        created = client.post(
            "/api/dishes",
            data={"name": "冒烟测试菜", "price_stars": "2"},
            files={"image": ("x.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        )
        assert created.status_code == 201, created.text
        new_id = created.json()["id"]
        assert client.delete(f"/api/dishes/{new_id}").status_code == 204
        assert client.delete(f"/api/dishes/{new_id}").status_code == 404
        assert all(d["id"] != new_id for d in client.get("/api/menu").json())

    print("smoke ok")


if __name__ == "__main__":
    main()
