from fastapi import FastAPI

from .db import read_only_cursor

app = FastAPI(title="Ask Your Database")


@app.get("/health")
def health():
    with read_only_cursor() as cur:
        cur.execute("select count(*) from sales.orders")
        orders = cur.fetchone()[0]
        cur.execute("select current_user, current_setting('transaction_read_only')")
        user, read_only = cur.fetchone()
    return {"status": "ok", "orders": orders, "connected_as": user, "read_only": read_only}
