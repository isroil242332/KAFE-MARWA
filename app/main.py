import os
import sqlite3
import uuid
from datetime import datetime, time
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR.parent / ".env")
DB_PATH = os.getenv("DATABASE_PATH", str(BASE_DIR / "cafe.db"))
SHOP_ID = os.getenv("YOOKASSA_SHOP_ID", "")
SHOP_SECRET = os.getenv("YOOKASSA_SECRET_KEY", "")
PUBLIC_URL = os.getenv("PUBLIC_URL", "http://localhost:8000").rstrip("/")
TIMEZONE = os.getenv("TIMEZONE", "Europe/Moscow")
OPEN_TIME = time(9, 0)
CLOSE_TIME = time(23, 0)
CURRENCY = "RUB"

app = FastAPI(title="KAFE MARWA", version="0.1.0")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

MENU = [
    {"id": "manti", "category": "Горячее", "name": "Манты", "description": "Домашние манты с говядиной", "price": 450, "emoji": "🥟"},
    {"id": "plov", "category": "Горячее", "name": "Плов", "description": "Рассыпчатый рис, говядина и специи", "price": 520, "emoji": "🍛"},
    {"id": "lagman", "category": "Горячее", "name": "Лагман", "description": "Тянутая лапша в наваристом бульоне", "price": 490, "emoji": "🍜"},
    {"id": "samsa", "category": "Выпечка", "name": "Самса", "description": "Слоёная выпечка с мясной начинкой", "price": 180, "emoji": "🥐"},
    {"id": "salad", "category": "Салаты", "name": "Ачичук", "description": "Свежие томаты, лук и зелень", "price": 250, "emoji": "🥗"},
    {"id": "tea", "category": "Напитки", "name": "Чайник чая", "description": "Ароматный чай на компанию", "price": 300, "emoji": "🫖"},
]

class Item(BaseModel):
    id: str
    quantity: int = Field(ge=1, le=30)

class OrderRequest(BaseModel):
    items: list[Item] = Field(min_length=1)
    fulfillment: str
    payment_method: str
    name: str = Field(min_length=2, max_length=100)
    phone: str = Field(min_length=7, max_length=30)
    address: str | None = Field(default=None, max_length=300)
    comment: str | None = Field(default=None, max_length=500)

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

@app.on_event("startup")
def startup():
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY, created_at TEXT NOT NULL, name TEXT NOT NULL,
            phone TEXT NOT NULL, fulfillment TEXT NOT NULL, address TEXT,
            comment TEXT, items_json TEXT NOT NULL, total INTEGER NOT NULL,
            payment_method TEXT NOT NULL, payment_id TEXT, payment_status TEXT NOT NULL
        )""")

def is_open():
    local_time = datetime.now(ZoneInfo(TIMEZONE)).time().replace(tzinfo=None)
    return OPEN_TIME <= local_time < CLOSE_TIME

@app.get("/", response_class=HTMLResponse)
def home():
    return (BASE_DIR / "static" / "index.html").read_text(encoding="utf-8")

@app.get("/api/config")
def config():
    return {"currency": CURRENCY, "opening_hours": "09:00–23:00", "is_open": is_open(),
            "payments_ready": bool(SHOP_ID and SHOP_SECRET)}

@app.get("/api/menu")
def get_menu():
    return MENU

@app.post("/api/orders")
async def create_order(payload: OrderRequest):
    if not is_open():
        raise HTTPException(409, "Заказы принимаются ежедневно с 09:00 до 23:00")
    if payload.fulfillment not in {"pickup", "delivery"}:
        raise HTTPException(422, "Выберите доставку или самовывоз")
    if payload.payment_method not in {"bank_card", "sbp"}:
        raise HTTPException(422, "Недоступный способ оплаты")
    if payload.fulfillment == "delivery" and not payload.address:
        raise HTTPException(422, "Для доставки укажите адрес")
    if not SHOP_ID or not SHOP_SECRET:
        raise HTTPException(503, "Онлайн-оплата ещё не подключена. Добавьте ключи ЮKassa в окружение сервера.")

    items_by_id = {item["id"]: item for item in MENU}
    order_lines, total = [], 0
    for line in payload.items:
        product = items_by_id.get(line.id)
        if not product:
            raise HTTPException(422, f"Блюдо недоступно: {line.id}")
        line_total = product["price"] * line.quantity
        total += line_total
        order_lines.append({"id": product["id"], "name": product["name"],
                            "quantity": line.quantity, "unit_price": product["price"]})
    order_id = str(uuid.uuid4())
    with db() as conn:
        conn.execute("""INSERT INTO orders
            (id, created_at, name, phone, fulfillment, address, comment, items_json,
             total, payment_method, payment_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')""",
            (order_id, datetime.now(ZoneInfo(TIMEZONE)).isoformat(), payload.name,
             payload.phone, payload.fulfillment, payload.address, payload.comment,
             json.dumps(order_lines, ensure_ascii=False), total, payload.payment_method))

    payment_data = {
        "amount": {"value": f"{Decimal(total):.2f}", "currency": CURRENCY},
        "capture": True,
        "confirmation": {"type": "redirect", "return_url": f"{PUBLIC_URL}/?order={order_id}"},
        "payment_method_data": {"type": payload.payment_method},
        "description": f"KAFE MARWA — заказ {order_id[:8]}",
        "metadata": {"order_id": order_id},
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                "https://api.yookassa.ru/v3/payments", json=payment_data,
                auth=(SHOP_ID, SHOP_SECRET),
                headers={"Idempotence-Key": order_id, "Content-Type": "application/json"})
        response.raise_for_status()
        payment = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        with db() as conn:
            conn.execute("UPDATE orders SET payment_status='payment_failed' WHERE id=?", (order_id,))
        raise HTTPException(502, "Не удалось создать платёж. Попробуйте ещё раз или свяжитесь с кафе.") from exc
    confirmation_url = payment.get("confirmation", {}).get("confirmation_url")
    if not confirmation_url or not payment.get("id"):
        raise HTTPException(502, "Платёжный сервис вернул неполный ответ")
    with db() as conn:
        conn.execute("UPDATE orders SET payment_id=? WHERE id=?", (payment["id"], order_id))
    return {"order_id": order_id, "confirmation_url": confirmation_url, "total": total, "currency": CURRENCY}

@app.get("/api/orders/{order_id}")
def get_order(order_id: str):
    with db() as conn:
        row = conn.execute("SELECT id, payment_status, total FROM orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Заказ не найден")
    return dict(row)

@app.post("/api/payments/yookassa-webhook")
async def yookassa_webhook(request: Request):
    event = await request.json()
    payment_obj = event.get("object", {})
    payment_id = payment_obj.get("id")
    if not payment_id:
        raise HTTPException(400, "Нет идентификатора платежа")
    # Webhook payloads are not trusted: verify payment status through the authenticated API.
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(f"https://api.yookassa.ru/v3/payments/{payment_id}",
                                        auth=(SHOP_ID, SHOP_SECRET))
        response.raise_for_status()
        verified = response.json()
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Не удалось проверить платёж") from exc
    with db() as conn:
        conn.execute("UPDATE orders SET payment_status=? WHERE payment_id=?",
                     (verified.get("status", "pending"), payment_id))
    return {"ok": True}
