# Admin MFA (TOTP) — Ringoo

## Временное отключение (текущий режим)

Чтобы staff входил **только по телефону и паролю** без Google Authenticator:

1. В `.env` / `.env.production` на сервере: `ADMIN_OTP_ENABLED=0`
2. Перезапустить контейнер `web` (compose подхватывает `${ADMIN_OTP_ENABLED:-0}`).

При `ADMIN_OTP_ENABLED=0`:

- Django Admin HTML — обычный вход staff, без OTPAdminSite / TOTP-поля
- Admin API — без требования JWT-claim `admin_mfa`
- Next Admin — после пароля сразу доступ (без экрана TOTP)

Права `is_staff`, группы `ringoo_*`, JWT и пароли **не отключаются**.  
Устройства TOTP в БД **не удаляются** — при возврате MFA они снова используются.

## Включение MFA обратно

1. `ADMIN_OTP_ENABLED=1` в env
2. Перезапуск `web`
3. Enrollment для каждого staff/superuser (см. ниже)

## Что защищено при `ADMIN_OTP_ENABLED=1`

1. **Django Admin HTML** — `OTPAdminSite` + `OTPMiddleware`.
2. **Admin API** `/api/v1/admin/*` — permission `AdminMfaVerified` (JWT claim `admin_mfa=1`).
3. **Next Admin** — `GET /auth/staff-access/` требует тот же claim; UI: `/admin/login` → пароль → TOTP.

Парольный `POST /auth/token/` **никогда** не выдаёт `admin_mfa`.  
`POST /auth/token/refresh/` **не** добавляет claim, если его не было в refresh.

Покупатели (не staff) не затрагиваются.

## Первичный enrollment (первый суперпользователь)

На VPS / в контейнере web (после createsuperuser):

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec web \
  python manage.py shell -c "
from django.contrib.auth import get_user_model
from django_otp.plugins.otp_totp.models import TOTPDevice
U = get_user_model()
u = U.objects.filter(is_superuser=True).first()
assert u, 'no superuser'
d, created = TOTPDevice.objects.get_or_create(user=u, name='default', defaults={'confirmed': True})
print('user', u.phone, 'device_id', d.id, 'created', created)
print('Scan QR via Django Admin OTP setup or use d.config_url in a secure channel once')
print(d.config_url)
"
```

Отсканируйте `config_url` в Google Authenticator / Aegis **один раз**, затем удалите вывод из истории терминала.

Альтернатива: войти в Django Admin после создания device через UI django-otp (если доступен).

## Ежедневный вход в Next Admin (когда MFA включена)

1. Телефон + пароль.
2. Код TOTP.
3. Сервер выдаёт новые JWT с `admin_mfa=1`.

## Роли в Next Admin

| Роль | Как назначить | Доступ |
|------|---------------|--------|
| Покупатель | нет staff | только сайт |
| Сотрудник (staff) | «Выдать staff» + нужные галочки групп | разделы по группам |
| Администратор | «Назначить администратором» | staff + все операционные `ringoo_*` (не superuser) |
| Суперпользователь | только отдельно / Django | полный обход групп |

Назначать staff / группы / роль администратора может **только суперпользователь**.

## Recovery (контролируемое)

**Запрещено:** recovery только по телефону, публичный reset MFA, коды в логах.

Процедура:

1. Доступ к VPS по SSH-ключу (владелец).
2. Бэкап БД.
3. Удалить TOTP devices пользователя в shell (audit вручную).
4. Создать новое устройство.
5. Записать действие в `AuditLog` / ops-журнал.

Не создавайте shared bypass-secret.

## Статус

| Шаг | Статус |
|-----|--------|
| Серверный gate + тесты | VERIFIED локально |
| Временное `ADMIN_OTP_ENABLED=0` | поддерживается кодом и compose |
| Enrollment конкретного админа на VPS | **требует ручного действия** при MFA=1 |
