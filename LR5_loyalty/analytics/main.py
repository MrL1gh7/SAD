from fastapi import FastAPI, HTTPException

from common.subscriber import lifespan_for

stores = {}
received = 0


async def update_statistics(event):
    global received
    store_id = event["store_id"]
    store = stores.setdefault(store_id, {
        "store_id": store_id,
        "purchase": 0, "return": 0, "redeem": 0, "rejected": 0,
        "points_earned": 0, "points_returned": 0, "points_redeemed": 0,
    })
    received += 1
    if event["status"] == "rejected":
        store["rejected"] += 1
        return

    kind = event["type"]
    store[kind] += 1
    field = {
        "purchase": "points_earned",
        "return": "points_returned",
        "redeem": "points_redeemed",
    }[kind]
    store[field] += abs(event["points_delta"])


app = FastAPI(title="Статистика магазинов",
              lifespan=lifespan_for("analytics.events", update_statistics))


@app.get("/stores")
async def all_stores():
    return list(stores.values())


@app.get("/stores/{store_id}")
async def get_store(store_id: str):
    if store_id not in stores:
        raise HTTPException(404, "У магазина ещё нет операций")
    return stores[store_id]


@app.get("/stats")
async def stats():
    return {"received": received}
