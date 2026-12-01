"""
Общий throttling для API (задача 2.6.2).

Разные лимиты для read-only (каталог, магазины, контент) и остальных endpoints.
Отдельный лимит на создание заказа (защита от злоупотреблений).
"""

import ipaddress

from django.core.exceptions import ImproperlyConfigured

from rest_framework.settings import api_settings
from rest_framework.throttling import AnonRateThrottle, SimpleRateThrottle, UserRateThrottle


class DynamicThrottleRatesMixin:
    """
    DRF кэширует SimpleRateThrottle.THROTTLE_RATES при импорте модуля; после
    django.test.override_settings(REST_FRAMEWORK=...) словарь в settings и класс
    расходятся. Читаем лимиты из api_settings при каждом создании throttle.
    """

    def get_rate(self):
        if not getattr(self, "scope", None):
            msg = "You must set either `.scope` or `.rate` for '%s' throttle" % (self.__class__.__name__,)
            raise ImproperlyConfigured(msg)
        try:
            return api_settings.DEFAULT_THROTTLE_RATES[self.scope]
        except KeyError:
            msg = "No default throttle rate set for '%s' scope" % self.scope
            raise ImproperlyConfigured(msg)


def _ip_is_private(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


class PrivateNetworkExemptMixin:
    """
    Прямой hop Next.js SSR → Django (Docker DNS web:8000) идёт с REMOTE_ADDR
    из приватной сети. Без исключения все SSR-запросы делят один anon-ключ и
    после ~300/час начинают получать 429 → витрина отдаёт ложные 404.
    Браузерный /api/v1 прокси сохраняет X-Forwarded-For клиента и не затронут.
    """

    def allow_request(self, request, view):
        remote = (request.META.get("REMOTE_ADDR") or "").strip()
        if remote and _ip_is_private(remote):
            return True
        return super().allow_request(request, view)


class AnonReadRateThrottle(PrivateNetworkExemptMixin, DynamicThrottleRatesMixin, AnonRateThrottle):
    """Повышенный лимит для анонимных запросов к read-only endpoints."""

    scope = "anon_read"


class UserReadRateThrottle(DynamicThrottleRatesMixin, UserRateThrottle):
    """Повышенный лимит для авторизованных запросов к read-only endpoints."""

    scope = "user_read"


class OrderCreateRateThrottle(DynamicThrottleRatesMixin, UserRateThrottle):
    """Ограничение частоты создания заказов: 20/час для авторизованных."""

    scope = "order_create"


class OrderCreateAnonRateThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """Ограничение частоты создания заказов гостями: 10/час по IP."""

    scope = "order_create_anon"


def _extract_order_number(request) -> str:
    raw = ""
    if hasattr(request, "query_params"):
        raw = (request.query_params.get("order_number") or "").strip()
    if not raw:
        data = getattr(request, "data", None) or {}
        try:
            raw = str(data.get("order_number") or "").strip()
        except Exception:
            raw = ""
    return raw[:64]


class OrderTrackAnonThrottle(DynamicThrottleRatesMixin, SimpleRateThrottle):
    """
    Лимит отслеживания заказа: по IP для всех (включая authenticated),
    чтобы авторизованный пользователь не обходил anon-лимит.
    """

    scope = "order_track"

    def get_cache_key(self, request, view):
        if self.rate is None:
            return None
        ident = self.get_ident(request) or "unknown"
        return self.cache_format % {"scope": self.scope, "ident": ident}


class OrderTrackByNumberThrottle(DynamicThrottleRatesMixin, SimpleRateThrottle):
    """Доп. лимит на один номер заказа (защита от перебора телефонов)."""

    scope = "order_track_number"

    def get_cache_key(self, request, view):
        if self.rate is None:
            return None
        order_number = _extract_order_number(request)
        if not order_number:
            return None
        ident = f"{self.get_ident(request) or 'unknown'}:{order_number}"
        return self.cache_format % {"scope": self.scope, "ident": ident}


class OrderRateAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """Лимит отправки оценки заказа без авторизации."""

    scope = "order_rate"


class AuthLoginAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """Лимит POST /auth/token/ (подбор пароля, DoS)."""

    scope = "auth_login"


class AuthRegisterAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """Лимит POST /auth/register/ (массовая регистрация)."""

    scope = "auth_register"


class AuthRefreshAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """Лимит POST /auth/token/refresh/ (злоупотребление refresh / DoS)."""

    scope = "auth_refresh"


class AuthMfaVerifyUserThrottle(DynamicThrottleRatesMixin, UserRateThrottle):
    """Лимит POST /auth/mfa/verify/ (подбор TOTP)."""

    scope = "auth_mfa_verify"


class CartReadRateThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """GET корзины — гости и авторизованные (по IP / user)."""

    scope = "cart_read"


class CartWriteRateThrottle(DynamicThrottleRatesMixin, UserRateThrottle):
    """Мутации корзины для авторизованных."""

    scope = "cart_write"


class CartWriteAnonRateThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """Добавление в корзину гостем."""

    scope = "cart_write_anon"


class CrmCreateAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """POST заявки «нет в наличии» (гость)."""

    scope = "crm_create"


class LegalAnalyticsAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """POST согласия на cookie аналитики."""

    scope = "legal_analytics"


class PaymentPayAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """POST /orders/{id}/pay/ (гость по IP) — защита от спама register.do."""

    scope = "payment_pay_anon"


class PaymentPayUserThrottle(DynamicThrottleRatesMixin, UserRateThrottle):
    """POST /orders/{id}/pay/ (авторизованный)."""

    scope = "payment_pay_user"


class PaymentCallbackAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """POST /payments/sber/callback/ — смягчение flood; банк шлёт редко."""

    scope = "payment_callback"


class PaymentStatusAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """GET /orders/{id}/payment/ — ограничение polling → getOrderStatusExtended."""

    scope = "payment_status_anon"


class PaymentStatusUserThrottle(DynamicThrottleRatesMixin, UserRateThrottle):
    """GET /orders/{id}/payment/ для авторизованных."""

    scope = "payment_status_user"


class ReviewCreateAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """SEC-004: POST создания отзыва (гость по IP)."""

    scope = "review_create_anon"


class ReviewCreateUserThrottle(DynamicThrottleRatesMixin, UserRateThrottle):
    """SEC-004: POST создания отзыва (авторизованный)."""

    scope = "review_create"


class YooKassaWebhookThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """
    SEC-007: отдельный лимит на webhook ЮKassa (по IP).
    Не единственная защита — paid только после re-fetch API.
    """

    scope = "yookassa_webhook"


class PasswordResetAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """SEC-009: запрос восстановления пароля."""

    scope = "password_reset"


class PasswordResetConfirmAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """SEC-009: подтверждение нового пароля по токену."""

    scope = "password_reset_confirm"


class GuestAccessRecoverAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """SEC-006: запрос восстановления гостевого доступа к заказу."""

    scope = "guest_access_recover"


class GuestAccessRecoverConfirmAnonThrottle(DynamicThrottleRatesMixin, AnonRateThrottle):
    """SEC-006: подтверждение recovery-токена гостевого заказа."""

    scope = "guest_access_recover_confirm"
