import argparse
import json
import os
import re
import subprocess
import time
from http.client import RemoteDisconnected
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


URL = os.getenv("LR6_GRAPHQL_URL", "http://127.0.0.1:8000/graphql")
COMPOSE_FILE = Path(__file__).with_name("docker-compose.yml")
QUERY_A = """
query A($status: OrderStatus) {
  orders(status: $status) {
    id status total customerName
    restaurant { name }
    items { quantity price dish { name } }
  }
}
""".strip()
ORDER_FIELDS = "id status total customerName deliveryAddress cancelReason createdAt"
NEW_ORDER = f"""
mutation NewOrder($input: CreateOrderInput!) {{
  createOrder(input: $input) {{
    {ORDER_FIELDS}
    items {{ quantity price amount dish {{ id name }} }}
  }}
}}
""".strip()


def request(query, variables=None):
    payload = json.dumps({"query": query, "variables": variables or {}}).encode()
    with urlopen(Request(URL, payload, {"Content-Type": "application/json"}), timeout=30) as reply:
        return reply.status, json.load(reply)


def ready():
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if request("{ __typename }")[1]["data"]["__typename"] == "Query":
                return
        except (URLError, KeyError, TimeoutError, RemoteDisconnected):
            time.sleep(1)
    raise RuntimeError("GraphQL не начал принимать запросы")


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def api_log(project):
    command = ["docker", "compose", "--ansi", "never", "-f", str(COMPOSE_FILE)]
    if project:
        command.extend(["-p", project])
    return subprocess.check_output(
        [*command, "logs", "--no-color", "api"],
        text=True, encoding="utf-8", errors="replace",
    ).splitlines()


def measure(project, directory, mode):
    records = []
    for label, variables in (("CANCELLED", {"status": "CANCELLED"}),
                             ("READY", {"status": "READY"}), ("ALL", {})):
        before = api_log(project)
        status, response = request(QUERY_A, variables)
        assert status == 200 and not response.get("errors"), response
        after = api_log(project)
        assert after[:len(before)] == before, "Журнал изменился во время подсчёта"
        statements = [line for line in after[len(before):]
                      if re.search(r"sqlalchemy\.engine\.Engine\s+SELECT\b", line)]
        orders = response["data"]["orders"]
        expected = 4 if mode == "batch" else 1 + 2 * len(orders) + sum(
            len(order["items"]) for order in orders
        )
        assert len(statements) == expected, (label, mode, len(statements), expected)
        record = {"status": label, "orders": len(orders), "selects": len(statements)}
        records.append(record)
        (directory / f"sql_{mode}_{label}.log").write_text(
            "\n".join(statements) + "\n", encoding="utf-8"
        )
        write(directory / f"query_a_{mode}_{label}.json",
              {"query": QUERY_A, "variables": variables, "response": response})
    write(directory / f"counts_{mode}.json", records)
    print(json.dumps(records))


def verify(directory):
    records = []

    def run(label, query, variables=None, error=None):
        http_status, response = request(query, variables)
        assert http_status == 200, (label, http_status)
        if error is None:
            assert not response.get("errors"), response
        else:
            assert response["errors"][0]["extensions"]["code"] == error, response
            assert list(response["data"].values()) == [None], response
        records.append(dict(label=label, query=query, variables=variables or {},
                            http_status=http_status, response=response))
        return response["data"]

    details = """
query Details($id: ID!) {
  order(id: $id) {
    id status customerName deliveryAddress total createdAt cancelReason
    restaurant { id name address dishes { id name price } }
    items { quantity price amount dish { id name price } }
  }
}
""".strip()
    detail = run("Получение заказа со связанными данными", details, {"id": "1"})["order"]
    assert len(detail["restaurant"]["dishes"]) == 10 and len(detail["items"]) == 2
    accepted = run("Фильтр ACCEPTED", "{ orders(status: ACCEPTED) { id status } }")["orders"]
    assert len(accepted) == 20 and all(row["status"] == "ACCEPTED" for row in accepted)

    data = {"restaurantId": "1", "customerName": "Анна", "deliveryAddress": "ул. Учебная, 6",
            "items": [{"dishId": "1", "quantity": 2}, {"dishId": "2", "quantity": 1}]}
    order = run("Создание заказа", NEW_ORDER, {"input": data})["createOrder"]
    assert order["status"] == "CREATED" and order["total"] == "541.50"
    id = order["id"]
    for field, status in (("acceptOrder", "ACCEPTED"), ("markOrderReady", "READY"),
                          ("markOrderDelivered", "DELIVERED")):
        mutation = f"mutation Change($id: ID!) {{ {field}(id: $id) {{ id status total }} }}"
        assert run(field, mutation, {"id": id})[field]["status"] == status

    wrong = dict(data, items=[{"dishId": "11", "quantity": 1}])
    run("Блюдо другого ресторана", NEW_ORDER, {"input": wrong}, "VALIDATION_ERROR")
    accept = "mutation Accept($id: ID!) { acceptOrder(id: $id) { id status } }"
    run("Попытка принять отменённый заказ", accept, {"id": "5"}, "TRANSITION_NOT_ALLOWED")
    verify_status = "query Status($id: ID!) { order(id: $id) { id status cancelReason } }"
    assert run("Статус после отклонённого перехода", verify_status, {"id": "5"})[
        "order"
    ]["status"] == "CANCELLED"
    run("Несуществующий заказ", accept, {"id": "999999"}, "NOT_FOUND")
    assert run("Проверка чтения отсутствующего заказа", verify_status, {"id": "999999"})[
        "order"
    ] is None

    cancelled = run("Создание заказа для отмены", NEW_ORDER, {"input": data})["createOrder"]
    cancel = """
mutation Cancel($id: ID!, $reason: String!) {
  cancelOrder(id: $id, reason: $reason) { id status cancelReason }
}
""".strip()
    run("Короткая причина отмены", cancel, {"id": cancelled["id"], "reason": "Не"},
        "VALIDATION_ERROR")
    result = run("Отмена заказа", cancel, {"id": cancelled["id"], "reason": "Изменились планы"})
    assert result["cancelOrder"]["status"] == "CANCELLED"
    write(directory / "http_checks.json", records)
    print(f"Проверено операций HTTP: {len(records)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("single", "batch", "verify"))
    parser.add_argument("--project")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    ready()
    if args.mode == "verify":
        verify(args.out)
    else:
        measure(args.project, args.out, args.mode)


if __name__ == "__main__":
    main()
