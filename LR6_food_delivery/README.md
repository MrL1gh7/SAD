# ЛР6. Реализация GraphQL-интерфейса

Сервис доставки еды на FastAPI, Strawberry и PostgreSQL. GraphiQL доступен по адресу
`http://localhost:8000/graphql`. Заказы хранятся в PostgreSQL, события подписки
передаются между асинхронными задачами одного процесса API.

## Запуск

```text
docker compose up -d --build --wait
docker compose run --rm api python -m app.seed
```

Для запроса А в журнале `docker compose logs api` видны выполненные SQL-запросы.
Режим без пакетной загрузки включается переменной `USE_DATALOADER=0`.
После смены переменной пересоздайте `api` командой
`docker compose up -d --force-recreate api`.
`USE_DATALOADER=1` включает пакетную загрузку и используется по умолчанию.

`python check_lab.py single --out <каталог>` сохраняет результат замера без DataLoader.
`python check_lab.py batch --out <каталог>` сохраняет результат с DataLoader.
`python check_lab.py verify --out <каталог>` выполняет запросы и мутации.
Для сопоставимых замеров сначала загрузите учебные данные, затем выполните оба замера
и после этого запускайте изменение заказов. Для другого имени проекта Compose используйте
`--project <имя>`. Проверка читает журнал `api`, поэтому параллельные запросы
к API во время замера повлияют на результат.

Подписку `orderStatusChanged` можно запустить в одной вкладке GraphiQL,
а мутации для того же заказа выполнить в другой.
`docker compose stop` останавливает контейнеры с сохранением данных.
