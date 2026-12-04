"""Проверка работающего стека через HTTP. Только стандартная библиотека."""
import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

API = os.getenv("API_URL", "http://127.0.0.1:8000")
NOTIFIER = os.getenv("NOTIFIER_URL", "http://127.0.0.1:8001")
ANALYTICS = os.getenv("ANALYTICS_URL", "http://127.0.0.1:8002")


def request(url, expected=200, data=None):
    body = json.dumps(data).encode() if data is not None else None
    headers = {"Content-Type": "application/json"} if body else {}
    try:
        response = urlopen(Request(url, data=body, headers=headers), timeout=5)
    except HTTPError as error:
        response = error
    with response:
        assert response.code == expected, (url, response.code, response.read())
        return json.load(response)


def wait_for(check, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.1)
    raise AssertionError("Событие не дошло за отведённое время")


def run(unsubscribed):
    run_id = uuid4().hex[:8]
    customer = f"C-{run_id}"
    store = f"S-{run_id}"
    check = f"{store}-receipt"
    now = datetime.now(timezone.utc)
    request(API + "/health")
    request(API + f"/accounts/{customer}", 404)
    request(ANALYTICS + f"/stores/{store}", 404)
    start_notifier = request(NOTIFIER + "/stats")
    start_analytics = request(ANALYTICS + "/stats")
    silent_balance = 0
    if unsubscribed:
        try:
            silent_balance = request(API + f"/accounts/{unsubscribed}")["balance"]
        except AssertionError as error:
            if not isinstance(error.args[0], tuple) or error.args[0][1] != 404:
                raise

    def payload(number, kind, customer_id=customer, check_number=check,
                store_id=store, **extra):
        return dict(operation_id=f"{run_id}-{number}", type=kind, customer_id=customer_id,
                    store_id=store_id, check_number=check_number,
                    occurred_at=(now - timedelta(seconds=number)).isoformat(), **extra)

    def send(data, delta, balance, reason=None):
        oid = data["operation_id"]
        assert request(API + "/operations", 202, data) == {"operation_id": oid}

        def poll():
            try:
                return request(API + f"/operations/{oid}")
            except AssertionError as error:
                if isinstance(error.args[0], tuple) and error.args[0][1] == 404:
                    return None
                raise

        row = wait_for(poll)
        assert row["status"] == ("rejected" if reason else "applied"), row
        assert (row["points_delta"], row["balance_after"], row["reject_reason"]) == (
            delta, balance, reason
        ), row
        print(f"{data['type']:8} {row['status']:8} {delta:+4}  "
              f"balance={balance:4}  {reason or '-'}", flush=True)
        return row

    purchase = payload(1, "purchase", amount="2490.00")
    request(API + "/operations", 422, payload(0, "purchase", amount="0"))
    request(API + "/operations", 422, payload(0, "return", amount=None))
    request(API + "/operations", 422, payload(0, "redeem", amount="10", points=True))
    original = send(purchase, 124, 124)
    send(payload(2, "purchase", amount="2490.00"), 0, 124, "duplicate_purchase")
    send(payload(3, "return", check_number="missing-" + run_id), 0, 124, "purchase_not_found")
    send(payload(4, "return", customer_id=customer + "-other"), 0, 0, "customer_mismatch")
    send(payload(5, "redeem", amount="100.00", points=150), 0, 124, "limit_exceeded")
    send(payload(6, "redeem", amount="1000.00", points=125), 0, 124, "insufficient_balance")
    send(payload(7, "redeem", amount="400.00", points=100), -100, 24)
    send(payload(8, "return"), -124, -100)
    send(payload(9, "return"), 0, -100, "already_returned")
    send(payload(10, "purchase", check_number=check + "-2", amount="1200"), 60, -40)
    if unsubscribed:
        send(payload(11, "purchase", customer_id=unsubscribed,
                     check_number=check + "-3", amount="200"), 10, silent_balance + 10)

    expected_events = 11 if unsubscribed else 10
    wait_for(lambda: request(ANALYTICS + "/stats")["received"]
             >= start_analytics["received"] + expected_events)
    wait_for(lambda: request(NOTIFIER + "/stats")["sent"] >= start_notifier["sent"] + 10)
    wait_for(lambda: request(NOTIFIER + "/stats")["received"]
             >= start_notifier["received"] + expected_events)

    account_url = API + f"/accounts/{customer}"
    store_url = ANALYTICS + f"/stores/{store}"
    notifications_url = NOTIFIER + "/notifications?" + urlencode({"customer_id": customer})
    account = request(account_url)
    assert account["balance"] == -40 and len(account["operations"]) == 9, account
    assert [row["operation_id"] for row in account["operations"]] == [
        f"{run_id}-{i}" for i in [10, 9, 8, 7, 6, 5, 3, 2, 1]
    ], account
    check_store = request(store_url)
    assert check_store == {
        "store_id": store, "purchase": 3 if unsubscribed else 2, "return": 1,
        "redeem": 1, "rejected": 6, "points_earned": 194 if unsubscribed else 184,
        "points_returned": 124, "points_redeemed": 100,
    }, check_store
    assert check_store in request(ANALYTICS + "/stores")
    notifications = request(notifications_url)
    assert len(notifications) == 9, notifications
    assert notifications[0]["text"] == "Начислено 124 баллов, баланс 124"
    if unsubscribed:
        assert request(NOTIFIER + "/notifications?" + urlencode({"customer_id": unsubscribed})) == []

    before_notifier = request(NOTIFIER + "/stats")
    before_analytics = request(ANALYTICS + "/stats")
    assert before_notifier == {
        "received": start_notifier["received"] + expected_events,
        "sent": start_notifier["sent"] + 10,
    }, before_notifier
    assert before_analytics == {"received": start_analytics["received"] + expected_events}

    oid = purchase["operation_id"]
    repeated = request(API + "/operations", 202, purchase)
    assert repeated == {"operation_id": oid}, repeated

    # Эти две операции идут после повтора. Дожидаемся их у обоих подписчиков.
    # Заодно проверяем суммы и баллы выше прежнего ограничения.
    big_customer = customer + "-large"
    big_store = store + "-large"
    big_check = check + "-large"
    big_points = 10**21 + 1
    big_amount = str(20 * big_points) + ".00"
    large = dict(customer_id=big_customer, store_id=big_store, check_number=big_check,
                 amount=big_amount)
    send(payload(12, "purchase", **large), big_points, big_points)
    send(payload(13, "redeem", points=big_points, **large), -big_points, 0)
    big_notifications = NOTIFIER + "/notifications?" + urlencode({"customer_id": big_customer})
    wait_for(lambda: len(request(big_notifications)) == 2)
    wait_for(lambda: request(ANALYTICS + "/stats")["received"]
             >= before_analytics["received"] + 2)

    assert request(API + f"/operations/{oid}") == original
    assert request(account_url) == account
    assert request(notifications_url) == notifications
    assert request(store_url) == check_store
    assert request(ANALYTICS + f"/stores/{big_store}")["points_redeemed"] == big_points
    assert request(API + f"/accounts/{big_customer}")["balance"] == 0
    after_notifier = request(NOTIFIER + "/stats")
    after_analytics = request(ANALYTICS + "/stats")
    assert after_notifier == {key: value + 2 for key, value in before_notifier.items()}
    assert after_analytics == {"received": before_analytics["received"] + 2}

    print("Повторный POST:", oid, "HTTP 202", repeated, flush=True)
    print(f"До и после повтора: баланс {account['balance']}, "
          f"история {len(account['operations'])}, уведомления {len(notifications)}. "
          "Содержимое списков и статистика магазина совпали.", flush=True)
    print("Счётчики до → после с учётом двух контрольных операций: "
          f"уведомления {before_notifier} → {after_notifier}, "
          f"аналитика {before_analytics} → {after_analytics}. "
          "Вклад повторного POST равен нулю.", flush=True)
    print(f"Сумма {big_amount}, списано {big_points} баллов: OK", flush=True)
    print("Баланс:", account["balance"], "| магазин:", check_store, flush=True)
    print("HTTP, расчёт баллов, повторный POST и обе очереди: OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--unsubscribed")
    run(parser.parse_args().unsubscribed)
