import os
from datetime import date as date_type
from typing import Optional, List

from fastapi import FastAPI, HTTPException, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, text

DATABASE_URL = os.environ.get("DATABASE_URL")
API_TOKEN = os.environ.get("API_TOKEN")
CORS_ORIGINS = os.environ.get("CORS_ORIGINS", "").split(",") if os.environ.get("CORS_ORIGINS") else []

if not DATABASE_URL:
    # Render supplies DATABASE_URL for Postgres. Locally you can set it.
    DATABASE_URL = "postgresql+psycopg://postgres:postgres@localhost:5432/postgres"

engine = create_engine(DATABASE_URL, pool_pre_ping=True)

app = FastAPI(title="Shopping API")

if CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in CORS_ORIGINS if o.strip()],
        allow_credentials=False,
        allow_methods=["*"] ,
        allow_headers=["*"] ,
    )


def auth(authorization: Optional[str] = Header(default=None)):
    if not API_TOKEN:
        return True
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    if token != API_TOKEN:
        raise HTTPException(status_code=403, detail="invalid token")
    return True


def init_db():
    ddl = """
    CREATE TABLE IF NOT EXISTS shops (
      id SERIAL PRIMARY KEY,
      date DATE NOT NULL,
      name TEXT NOT NULL,
      created_at TIMESTAMPTZ DEFAULT now()
    );

    CREATE TABLE IF NOT EXISTS items (
      id SERIAL PRIMARY KEY,
      shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
      name TEXT NOT NULL,
      planned_price NUMERIC DEFAULT 0,
      actual_price NUMERIC DEFAULT 0,
      is_bought BOOLEAN DEFAULT FALSE,
      created_at TIMESTAMPTZ DEFAULT now()
    );
    """
    with engine.begin() as conn:
        conn.execute(text(ddl))


@app.on_event("startup")
def _startup():
    init_db()


class ShopCreate(BaseModel):
    date: str
    name: str


class ItemCreate(BaseModel):
    shop_id: int
    name: str
    planned_price: float = Field(ge=0)


class ItemToggle(BaseModel):
    is_bought: bool


class ItemActual(BaseModel):
    actual_price: float = Field(ge=0)


@app.get("/api/day")
def get_day(date: Optional[str] = None, _=Depends(auth)):
    if not date:
        date = date_type.today().isoformat()

    with engine.begin() as conn:
        shops = conn.execute(
            text("SELECT id, name FROM shops WHERE date=:d ORDER BY id"),
            {"d": date},
        ).mappings().all()

        out_shops = []
        day_planned = 0.0
        day_actual = 0.0

        for s in shops:
            items = conn.execute(
                text("""
                SELECT id, name, planned_price, actual_price, is_bought
                FROM items
                WHERE shop_id=:sid
                ORDER BY id
                """),
                {"sid": s["id"]},
            ).mappings().all()

            its = []
            for it in items:
                pp = float(it["planned_price"] or 0)
                ap = float(it["actual_price"] or 0)
                bought = bool(it["is_bought"])
                day_planned += pp
                if bought:
                    day_actual += ap
                its.append({
                    "id": it["id"],
                    "name": it["name"],
                    "planned_price": pp,
                    "actual_price": ap,
                    "is_bought": bought,
                })

            out_shops.append({"id": s["id"], "name": s["name"], "items": its})

        # month totals (from items)
        ym = date[:7]
        rows = conn.execute(
            text("""
            SELECT i.planned_price, i.actual_price, i.is_bought
            FROM items i
            JOIN shops s ON s.id=i.shop_id
            WHERE to_char(s.date, 'YYYY-MM') = :ym
            """),
            {"ym": ym},
        ).mappings().all()
        month_planned = 0.0
        month_actual = 0.0
        for r in rows:
            month_planned += float(r["planned_price"] or 0)
            if bool(r["is_bought"]):
                month_actual += float(r["actual_price"] or 0)

    return {
        "date": date,
        "shops": out_shops,
        "totals": {
            "day_planned": day_planned,
            "day_actual": day_actual,
            "month_planned": month_planned,
            "month_actual": month_actual,
        },
    }


@app.post("/api/shop")
def create_shop(payload: ShopCreate, _=Depends(auth)):
    with engine.begin() as conn:
        r = conn.execute(
            text("INSERT INTO shops(date,name) VALUES (:d,:n) RETURNING id"),
            {"d": payload.date, "n": payload.name.strip()},
        ).mappings().one()
    return {"ok": True, "id": r["id"]}


@app.post("/api/item")
def create_item(payload: ItemCreate, _=Depends(auth)):
    with engine.begin() as conn:
        r = conn.execute(
            text("""
            INSERT INTO items(shop_id,name,planned_price,actual_price,is_bought)
            VALUES (:sid,:n,:pp,:pp,false)
            RETURNING id
            """),
            {"sid": payload.shop_id, "n": payload.name.strip(), "pp": payload.planned_price},
        ).mappings().one()
    return {"ok": True, "id": r["id"]}


@app.post("/api/item/{item_id}/toggle")
def toggle_item(item_id: int, payload: ItemToggle, _=Depends(auth)):
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE items SET is_bought=:b WHERE id=:id"),
            {"b": payload.is_bought, "id": item_id},
        )
    return {"ok": True}


@app.post("/api/item/{item_id}/actual")
def set_actual(item_id: int, payload: ItemActual, _=Depends(auth)):
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE items SET actual_price=:a WHERE id=:id"),
            {"a": payload.actual_price, "id": item_id},
        )
    return {"ok": True}
