# Контракт HTTP API 1С:УТ 11 для сайта Ringoo

**Статус:** этап B — каталог, регистрация и заказы (SiteOrders) на стороне сайта.  
**Дата:** 4 декабря 2026 (дополнение: распределение резервов, v1 — feature flag).

Базовый URL публикации: `{SERVER}/razrab/hs/`  
Переменные окружения сервера сайта:

| Переменная | Назначение |
| --- | --- |
| `ONE_C_API_BASE_URL` | Базовый адрес без завершающего слэша, напр. `https://SERVER/razrab/hs` |
| `ONE_C_LOGIN` | Логин пользователя API 1С (предпочтительно) |
| `ONE_C_PASSWORD` | Пароль (только env сервера; сменить, если светился в документах) |
| `ONE_C_API_USER` / `ONE_C_API_PASSWORD` | Синонимы (этап 1) |
| `ONE_C_API_TIMEOUT` | Таймаут секунд (по умолчанию 60) |
| `ONE_C_API_ENABLED` | `true` только для явных запросов из backend |
| `ONE_C_SYNC_PARTNER_ON_REGISTER` | Не включать в production без согласования |
| `ONE_C_ORDER_SYNC_ENABLED` | Асинхронная отправка заказов в 1С |
| `ONE_C_DEFAULT_WAREHOUSE_ID` | Устарело: не используется для sync; `warehouseId` = `Store.onec_warehouse_id` выбранного магазина |
| `ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED` | Аддитивные поля распределения резервов (`pickupStore`, `sourceWarehouseId`, `reserveAllocations`). **По умолчанию выкл.** Включать только после подтверждения специалиста 1С |
| `ONE_C_ORDER_SYNC_MAX_ATTEMPTS` | Лимит повторов при сети/500 |

Не использовать `/ut11_test/hs/` и не смешивать UUID из разных баз. Хост сервера не выдумывать — подтвердить у Алана/администратора 1С.

Авторизация: **HTTP Basic**. Кодировка UTF-8.

---

## 1. Подтверждённые методы

| Назначение | Метод | Путь | Ответ |
| --- | --- | --- | --- |
| Категории | `GET` | `CatalogFolders/folders` | XML |
| Товары, цены, остатки | `GET` | `CatalogProducts/products` | XML |
| Регистрация покупателя | `POST` | `SiteRegistration/registrate` | JSON |
| Заказ / оплата | `POST` | `SiteOrders/orders` | JSON |
| Отмена заказа | `POST` | `SiteOrders/orders/cancel` | JSON |

### 1.1. Категории / товары

См. прежние правила парсера. Остатки хранятся по складу **и** `seriesId` (`Stock.onec_series_id`).

### 1.2. Регистрация покупателя

Тело JSON: `lastName`, `firstName`, `middleName`, `phone`.

Успех `201`/`200`:

```json
{ "ClientId": "<uuid>", "created": true }
```

Сайт сохраняет `ClientId` в `users_user.onec_partner_id` и/или `orders_order.onec_client_id`.  
`partnerId` принимается только как совместимость со старыми ответами.  
После таймаута — `pending_review`, автоповтор запрещён.

### 1.3. Заказы (`SiteOrders/orders`) — базовый (legacy) формат

```json
{
  "orderId": "<uuid заказа сайта>",
  "orderNumber": "ORD-…",
  "orderDate": "2026-10-25T14:00:00+03:00",
  "warehouseId": "<uuid склада магазина выдачи>",
  "ClientId": "<uuid контрагента>",
  "paid": false,
  "items": [
    {
      "productCode": "00-00034618",
      "quantity": 1,
      "amount": 5500.00,
      "seriesId": "<uuid или null>"
    }
  ]
}
```

- `amount` — сумма **всей строки**, не цена единицы.
- Разные серии одного товара — отдельные строки с `quantity=1`.
- **`warehouseId` (верхний уровень)** = `Store.onec_warehouse_id` **магазина выдачи** (`Order.store`). Это точка получения покупателем, **не** обязательно единственный склад резерва.
- Онлайн: сначала `paid=false`, после оплаты — тот же payload с `paid=true` (из снимка).
- Наличные / при получении: `paid=false`.
- Снимок payload без `paid` хранится в `Order.onec_payload_snapshot`.
- Повторы с тем же `orderId`; `400`/`409`/`422` без бесконечных ретраев.

Ответ успеха: `documentId`, `documentNumber`, `documentType`, `created`, `posted`.

### 1.3.1. Распределение резервов (аддитивный контракт v1)

Включается только при `ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED=true` **после согласования с 1С**.  
Пока флаг выкл., Ringoo отправляет только legacy-формат выше.

**Смысл полей:**

| Поле | Смысл |
| --- | --- |
| `warehouseId` (корень) | Склад **магазина выдачи** (как в legacy). Не заменять на tech-sklad. |
| `pickupStore` | Явное описание магазина выдачи: `storeSlug`, `storeName`, `warehouseId` (= корню). |
| `items[].orderItemId` | Стабильный UUID строки `OrderItem` на сайте. |
| `items[].sourceStoreSlug` | Slug склада/магазина, где создан резерв. |
| `items[].sourceWarehouseId` | `Store.onec_warehouse_id` источника резерва. |
| `reserveAllocations[]` | Агрегат по `(productCode, seriesId, sourceWarehouseId)` для сверки. |
| `contractVersion` | Константа `orders-reserve-allocations-v1`. |

**Правила:**

1. Одна исходная позиция корзины при split-резерве становится **несколькими** `OrderItem` / строками `items` — по одному источнику.
2. Сумма `items[].quantity` = сумма `reserveAllocations[].reservedQuantity`.
3. Нельзя объединять разные источники в одну складскую строку.
4. Пустой / отсутствующий `onec_warehouse_id` у источника → заказ **не** отправляется в 1С (blocked).
5. Автоматические документы перемещения Ringoo **не** создаёт.
6. Физический остаток магазина выдачи **не** увеличивается до фактического поступления (учёт на стороне сайта: `transfer_state`).
7. Повторная отправка (`paid` transition / retry) использует **снимок** — то же распределение.
8. Отмена: `{ "orderId", "paid" }` без пересборки allocations; локально резерв снимается с каждого `source_store`.
9. Старые заказы без `source_store`: источник = магазин выдачи (backfill миграции 0014).
10. Изменение состава заказа после создания **не** поддерживается на сайте — только отмена / новый заказ.

**Пример: выдача Ватутина, резерв 3 + 2:**

```json
{
  "orderId": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
  "orderNumber": "ORD-20261204-demo",
  "orderDate": "2026-12-04T12:00:00+03:00",
  "warehouseId": "<WAREHOUSE-VATUTINA>",
  "ClientId": "<client-uuid>",
  "paid": false,
  "contractVersion": "orders-reserve-allocations-v1",
  "pickupStore": {
    "storeSlug": "vatutina-33",
    "storeName": "Ватутина, 33",
    "warehouseId": "<WAREHOUSE-VATUTINA>"
  },
  "items": [
    {
      "productCode": "00-00034618",
      "quantity": 3,
      "amount": 3000.00,
      "seriesId": null,
      "orderItemId": "<uuid-item-1>",
      "sourceStoreSlug": "vatutina-33",
      "sourceWarehouseId": "<WAREHOUSE-VATUTINA>"
    },
    {
      "productCode": "00-00034618",
      "quantity": 2,
      "amount": 2000.00,
      "seriesId": null,
      "orderItemId": "<uuid-item-2>",
      "sourceStoreSlug": "tech-sklad",
      "sourceWarehouseId": "<WAREHOUSE-TECH>"
    }
  ],
  "reserveAllocations": [
    {
      "productCode": "00-00034618",
      "seriesId": null,
      "sourceStoreSlug": "vatutina-33",
      "sourceWarehouseId": "<WAREHOUSE-VATUTINA>",
      "reservedQuantity": 3,
      "orderItemIds": ["<uuid-item-1>"]
    },
    {
      "productCode": "00-00034618",
      "seriesId": null,
      "sourceStoreSlug": "tech-sklad",
      "sourceWarehouseId": "<WAREHOUSE-TECH>",
      "reservedQuantity": 2,
      "orderItemIds": ["<uuid-item-2>"]
    }
  ]
}
```

**Инструкция для специалиста 1С:**

1. Принимать верхний `warehouseId` / `pickupStore` как **точку выдачи**, не как единственный склад резерва.
2. Резерв/списание номенклатуры вести по `items[].sourceWarehouseId` (или по `reserveAllocations`).
3. Не создавать автоперемещение из tech-sklad в Ватутину по этому API.
4. Идемпотентность по `orderId` сохранить; при повторе с тем же `orderId` не создавать второй документ.
5. Отмена — по `SiteOrders/orders/cancel` с тем же `orderId`.
6. Ответ Ringoo без изменения: `documentId`, `documentNumber`, `documentType`, `created`, `posted`.
7. Пока обработка новых полей на стороне 1С не готова — флаг на сайте **оставить выключенным**.

### 1.4. Отмена

```json
{ "orderId": "<uuid>", "paid": false }
```

`paid` = последнее принятое состояние документа. Возврат денег отдельно.

### 1.5. Остатки (импорт каталога) vs резерв сайта

- Физический `quantity` в `Stock` приходит из XML 1С (reconciliation).
- `reserved_quantity` на сайте создаётся Ringoo при оформлении заказа; импорт **не** затирает резерв.
- Доступно для новых заказов: `max(0, quantity - reserved_quantity)` по складу.
- Нельзя складывать «резерв 1С» и «резерв Ringoo» в одно поле без отдельного контракта.

---

## 2. Поведение сайта

1. После создания заказа — Celery `sync_order_to_onec_task(paid=false)`.
2. После `Payment.status=paid` — `sync_order_to_onec_task(paid=true)`.
3. После отмены заказа — `cancel_order_in_onec_task`.
4. Недоступность 1С не блокирует оформление на сайте.
5. Фискализация и callback от 1С — вне scope фазы B.
6. Распределение резервов (v1) уходит в payload только при включённом `ONE_C_ORDER_RESERVE_ALLOCATIONS_ENABLED`.

---

## 3. Внешние блокеры до реальных POST

- [ ] Подтверждён полный URL тестовой публикации `/razrab/hs/`
- [ ] UUID складов магазинов → `Store.onec_warehouse_id` для каждой точки
- [ ] Секреты только в env; пароль из старой инструкции сменён
- [ ] Явное разрешение на тестовые POST регистрации/заказов

---

## 4. Безопасная проверка

```bash
cd backend
python manage.py import_onec_catalog \
  --folders ../integration1CandKassa/Иерархия\ Папок.xml \
  --products ../integration1CandKassa/Товары.xml

# Тесты без сети:
python manage.py test tests.test_onec_http tests.test_onec_orders tests.test_onec_catalog
```

Не запускать `--apply` и реальные POST заказов на production без dry-run и согласования.
