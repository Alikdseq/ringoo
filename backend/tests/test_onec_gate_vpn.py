"""
Проверка URL 1С в журнале операций (_gate → assert_onec_base_url_configured) использует
тот же транспорт, что и OneCClient: https:// или доверенный http-origin внутри VPN.
Сеть не используется: транспорт подменяется (OneCClient._http_open).
"""

from __future__ import annotations

import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from apps.orders.models import OneCOperation
from apps.orders.tasks import dispatch_onec_operations_task
from apps.users.tasks import enqueue_partner_sync_after_register, sync_user_partner_to_onec_task
from integrations.onec import operations
from integrations.onec.client import OneCClient
from integrations.onec.orders import OneCOrderSyncBlocked, assert_onec_base_url_configured
from integrations.onec.registration import register_user_in_onec

User = get_user_model()

VPN_BASE = "http://192.168.10.2:1080/razrab/hs"
VPN_ORIGIN = "http://192.168.10.2:1080"
HTTPS_BASE = "https://example.test/razrab/hs"
PARTNER_ID = "8a1f6a0e-1111-4c2d-9e3f-0123456789ab"

VPN_ON = dict(ONE_C_ALLOW_HTTP_OVER_VPN=True, ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN])

API_SETTINGS = dict(
    ADMIN_OTP_ENABLED=False,
    ONE_C_API_ENABLED=True,
    ONE_C_LOGIN="site",
    ONE_C_PASSWORD="secret-pass",
    ONE_C_SYNC_CLAIM_STALE_SECONDS=900,
)


class _Resp:
    status = 201
    headers = {"Content-Type": "application/json; charset=utf-8"}

    def read(self, n: int = -1):
        return json.dumps({"partnerId": PARTNER_ID, "created": True}).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class AssertBaseUrlTests(SimpleTestCase):
    def assert_blocked(self, base: str):
        with override_settings(ONE_C_API_BASE_URL=base), patch.object(OneCClient, "_http_open") as opener:
            with self.assertRaises(OneCOrderSyncBlocked):
                assert_onec_base_url_configured()
        opener.assert_not_called()

    @override_settings(ONE_C_API_BASE_URL=HTTPS_BASE, ONE_C_ALLOW_HTTP_OVER_VPN=False, ONE_C_HTTP_ALLOWED_ORIGINS=[])
    def test_https_allowed(self):
        self.assertEqual(assert_onec_base_url_configured(), f"{HTTPS_BASE}/")

    @override_settings(ONE_C_API_BASE_URL=VPN_BASE, **VPN_ON)
    def test_trusted_vpn_http_origin_allowed(self):
        with patch.object(OneCClient, "_http_open") as opener:
            self.assertEqual(assert_onec_base_url_configured(), f"{VPN_BASE}/")
        opener.assert_not_called()

    @override_settings(ONE_C_ALLOW_HTTP_OVER_VPN=False, ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN])
    def test_http_blocked_when_flag_off(self):
        self.assert_blocked(VPN_BASE)

    @override_settings(**VPN_ON)
    def test_http_other_ip_blocked(self):
        self.assert_blocked("http://192.168.10.3:1080/razrab/hs")

    @override_settings(**VPN_ON)
    def test_http_other_port_blocked(self):
        self.assert_blocked("http://192.168.10.2:1081/razrab/hs")
        self.assert_blocked("http://192.168.10.2/razrab/hs")

    @override_settings(ONE_C_ALLOW_HTTP_OVER_VPN=True, ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN, "http://onec.example:1080"])
    def test_http_foreign_domain_blocked(self):
        self.assert_blocked("http://onec.example:1080/razrab/hs")
        self.assert_blocked("http://192.168.10.2.nip.io:1080/razrab/hs")

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True,
        ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN, "http://user:pass@192.168.10.2:1080"],
    )
    def test_userinfo_blocked(self):
        self.assert_blocked("http://user:pass@192.168.10.2:1080/razrab/hs")
        self.assert_blocked("http://192.168.10.2:1080@8.8.8.8:1080/razrab/hs")

    @override_settings(**VPN_ON)
    def test_invalid_url_blocked(self):
        for base in (
            "",
            "not a url",
            "192.168.10.2:1080/razrab/hs",
            "http://192.168.10.2:1080/other/hs",
            "http://192.168.10.2:abc/razrab/hs",
            "ftp://192.168.10.2:1080/razrab/hs",
        ):
            with self.subTest(base=base):
                self.assert_blocked(base)


class GateTests(SimpleTestCase):
    KINDS = (
        OneCOperation.KIND_REGISTER_PARTNER,
        OneCOperation.KIND_CREATE_ORDER,
        OneCOperation.KIND_CANCEL_ORDER,
    )

    @override_settings(ONE_C_API_BASE_URL=VPN_BASE, ONE_C_ORDER_SYNC_ENABLED=True, **API_SETTINGS, **VPN_ON)
    def test_all_kinds_pass_with_trusted_vpn_origin(self):
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                self.assertEqual(operations._gate(OneCOperation(kind=kind), None), "")

    @override_settings(
        ONE_C_API_BASE_URL=VPN_BASE,
        ONE_C_ORDER_SYNC_ENABLED=True,
        ONE_C_ALLOW_HTTP_OVER_VPN=False,
        ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN],
        **API_SETTINGS,
    )
    def test_all_kinds_config_blocked_with_untrusted_http(self):
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                self.assertEqual(operations._gate(OneCOperation(kind=kind), None), "config_blocked")

    @override_settings(ONE_C_API_BASE_URL="http://192.168.10.3:1080/razrab/hs", ONE_C_ORDER_SYNC_ENABLED=True, **API_SETTINGS, **VPN_ON)
    def test_all_kinds_config_blocked_with_foreign_ip(self):
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                self.assertEqual(operations._gate(OneCOperation(kind=kind), None), "config_blocked")


@override_settings(**API_SETTINGS)
class RegistrationOverVpnTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            phone="79007778811",
            password="longpassword1",
            first_name="Иван",
            last_name="Тестов",
        )

    @override_settings(
        ONE_C_API_BASE_URL=VPN_BASE,
        ONE_C_SYNC_PARTNER_ON_REGISTER=True,
        ONE_C_ALLOW_HTTP_OVER_VPN=False,
        ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN],
    )
    def test_blocked_url_gives_config_blocked_without_network(self):
        op = operations.ensure_user_registration_operation(self.user)
        with patch.object(OneCClient, "_http_open") as opener:
            outcome = operations.process_operation(op.pk)
        opener.assert_not_called()
        self.assertEqual(outcome["reason"], "config_blocked")
        self.assertTrue(outcome["skipped"])
        op.refresh_from_db()
        self.assertEqual(op.status, OneCOperation.STATUS_PENDING)
        self.assertEqual(op.attempts, 0)

    @override_settings(ONE_C_API_BASE_URL=VPN_BASE, ONE_C_SYNC_PARTNER_ON_REGISTER=True, **VPN_ON)
    def test_registration_over_trusted_vpn_not_blocked_by_https_only(self):
        with patch.object(OneCClient, "_http_open", return_value=_Resp()) as opener:
            result = register_user_in_onec(self.user)
        opener.assert_called_once()
        req = opener.call_args.args[0]
        self.assertEqual(req.full_url, f"{VPN_BASE}/SiteRegistration/registrate")
        self.assertTrue(req.get_header("Authorization").startswith("Basic "))
        self.assertEqual(result.partner_id, PARTNER_ID)
        self.user.refresh_from_db()
        self.assertEqual(self.user.onec_partner_id, PARTNER_ID)

    @override_settings(ONE_C_API_BASE_URL=VPN_BASE, ONE_C_SYNC_PARTNER_ON_REGISTER=False, **VPN_ON)
    def test_partner_flag_off_registration_not_sent(self):
        with (
            patch.object(OneCClient, "_http_open") as opener,
            patch("apps.users.tasks.sync_user_partner_to_onec_task.delay") as delay,
        ):
            enqueue_partner_sync_after_register(self.user)
            result = sync_user_partner_to_onec_task(str(self.user.pk))
        delay.assert_not_called()
        opener.assert_not_called()
        self.assertEqual(result, {"skipped": True, "reason": "flag_off"})
        self.assertFalse(OneCOperation.objects.filter(user=self.user).exists())

    @override_settings(
        ONE_C_API_BASE_URL=VPN_BASE,
        ONE_C_SYNC_PARTNER_ON_REGISTER=False,
        ONE_C_ORDER_SYNC_ENABLED=False,
        **VPN_ON,
    )
    def test_dispatcher_idle_when_both_flags_off(self):
        operations.ensure_user_registration_operation(self.user)
        with patch.object(OneCClient, "_http_open") as opener:
            result = dispatch_onec_operations_task()
        opener.assert_not_called()
        self.assertEqual(result, {"skipped": True, "reason": "sync_disabled"})

    @override_settings(
        ONE_C_API_BASE_URL=VPN_BASE,
        ONE_C_SYNC_PARTNER_ON_REGISTER=True,
        ONE_C_ORDER_SYNC_ENABLED=False,
        **VPN_ON,
    )
    def test_dispatcher_processes_registration_when_order_sync_off(self):
        op = operations.ensure_user_registration_operation(self.user)
        with patch.object(OneCClient, "_http_open", return_value=_Resp()) as opener:
            stats = dispatch_onec_operations_task()
        opener.assert_called_once()
        self.assertEqual(opener.call_args.args[0].full_url, f"{VPN_BASE}/SiteRegistration/registrate")
        self.assertEqual(stats["processed"], 1)
        self.assertEqual(stats["succeeded"], 1)
        op.refresh_from_db()
        self.assertEqual(op.status, OneCOperation.STATUS_SUCCEEDED)
        self.user.refresh_from_db()
        self.assertEqual(self.user.onec_partner_id, PARTNER_ID)
