"""POST к 1С по http:// внутри VPN: флаг + точный origin + частный IP (только моки, без сети)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from integrations.onec.client import (
    OneCClient,
    OneCClientError,
    _SameHostRedirectHandler,
)

VPN_BASE = "http://192.168.10.2:1080/razrab/hs"
VPN_ORIGIN = "http://192.168.10.2:1080"
PARTNER_ID = "44444444-4444-4444-8444-444444444444"


class _Resp:
    status = 201
    headers = {"Content-Type": "application/json; charset=utf-8"}

    def read(self, n: int = -1):
        return json.dumps({"partnerId": PARTNER_ID, "created": True}).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _client(base: str) -> OneCClient:
    return OneCClient(
        enabled=True, base_url=base, username="site_user", password="s3cr3t", timeout=5
    )


def _register(base: str):
    return _client(base).register_partner(
        last_name="Иванов", first_name="Иван", phone="79001112233"
    )


class OneCHttpOverVpnTests(SimpleTestCase):
    def assert_rejected_without_network(self, base: str):
        with patch.object(OneCClient, "_http_open") as opener:
            with self.assertRaises(OneCClientError) as ctx:
                _register(base)
            opener.assert_not_called()
            with self.assertRaises(OneCClientError):
                _client(base).create_or_update_order({"orderId": "x"})
            opener.assert_not_called()
        self.assertEqual(ctx.exception.status_code, 400)

    @override_settings(ONE_C_ALLOW_HTTP_OVER_VPN=False, ONE_C_HTTP_ALLOWED_ORIGINS=[])
    def test_https_allowed_with_vpn_flag_off(self):
        with patch.object(OneCClient, "_http_open", return_value=_Resp()) as opener:
            data = _register("https://example.test/razrab/hs")
        opener.assert_called_once()
        self.assertEqual(data["partnerId"], PARTNER_ID)

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True, ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN]
    )
    def test_http_vpn_origin_allowed(self):
        with patch.object(OneCClient, "_http_open", return_value=_Resp()) as opener:
            data = _register(VPN_BASE)
        opener.assert_called_once()
        req = opener.call_args.args[0]
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.full_url, f"{VPN_BASE}/SiteRegistration/registrate")
        self.assertTrue(req.get_header("Authorization").startswith("Basic "))
        self.assertEqual(data["partnerId"], PARTNER_ID)

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True,
        ONE_C_HTTP_ALLOWED_ORIGINS=[f"{VPN_ORIGIN}/", " HTTP://192.168.10.2:1080 "],
    )
    def test_allowlist_entry_trailing_slash_and_case_tolerated(self):
        with patch.object(OneCClient, "_http_open", return_value=_Resp()) as opener:
            _register(VPN_BASE)
        opener.assert_called_once()

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=False, ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN]
    )
    def test_http_rejected_when_flag_off(self):
        self.assert_rejected_without_network(VPN_BASE)

    @override_settings(ONE_C_ALLOW_HTTP_OVER_VPN=True, ONE_C_HTTP_ALLOWED_ORIGINS=[])
    def test_http_rejected_with_empty_allowlist(self):
        self.assert_rejected_without_network(VPN_BASE)

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True,
        ONE_C_HTTP_ALLOWED_ORIGINS=["http://192.168.10.5:1080"],
    )
    def test_http_rejected_when_origin_not_in_allowlist(self):
        self.assert_rejected_without_network(VPN_BASE)

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True, ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN]
    )
    def test_http_rejected_for_neighbour_vpn_ip(self):
        self.assert_rejected_without_network("http://192.168.10.3:1080/razrab/hs")

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True,
        ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN, "http://8.8.8.8:1080"],
    )
    def test_http_rejected_for_public_ip_even_if_allowlisted(self):
        self.assert_rejected_without_network("http://8.8.8.8:1080/razrab/hs")

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True,
        ONE_C_HTTP_ALLOWED_ORIGINS=[
            VPN_ORIGIN,
            "http://127.0.0.1:1080",
            "http://[::1]:1080",
            "http://169.254.169.254:1080",
            "http://[fe80::1]:1080",
            "http://224.0.0.1:1080",
            "http://[ff02::1]:1080",
            "http://0.0.0.0:1080",
            "http://[::]:1080",
            "http://240.0.0.1:1080",
        ],
    )
    def test_http_rejected_for_special_ips_even_if_allowlisted(self):
        special_cases = (
            ("loopback_v4", "http://127.0.0.1:1080/razrab/hs"),
            ("loopback_v6", "http://[::1]:1080/razrab/hs"),
            ("link_local_v4", "http://169.254.169.254:1080/razrab/hs"),
            ("link_local_v6", "http://[fe80::1]:1080/razrab/hs"),
            ("multicast_v4", "http://224.0.0.1:1080/razrab/hs"),
            ("multicast_v6", "http://[ff02::1]:1080/razrab/hs"),
            ("unspecified_v4", "http://0.0.0.0:1080/razrab/hs"),
            ("unspecified_v6", "http://[::]:1080/razrab/hs"),
            ("reserved_v4", "http://240.0.0.1:1080/razrab/hs"),
        )
        for label, base in special_cases:
            with self.subTest(kind=label, base=base):
                self.assert_rejected_without_network(base)

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True,
        ONE_C_HTTP_ALLOWED_ORIGINS=[
            VPN_ORIGIN,
            "http://onec.local:1080",
            "http://localhost:1080",
        ],
    )
    def test_http_rejected_for_hostname(self):
        self.assert_rejected_without_network("http://onec.local:1080/razrab/hs")
        self.assert_rejected_without_network("http://localhost:1080/razrab/hs")
        self.assert_rejected_without_network(
            "http://192.168.10.2.nip.io:1080/razrab/hs"
        )

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True,
        ONE_C_HTTP_ALLOWED_ORIGINS=[
            VPN_ORIGIN,
            "http://user:pass@192.168.10.2:1080",
            "http://user@192.168.10.2:1080",
        ],
    )
    def test_http_rejected_with_userinfo(self):
        self.assert_rejected_without_network(
            "http://user:pass@192.168.10.2:1080/razrab/hs"
        )
        self.assert_rejected_without_network("http://user@192.168.10.2:1080/razrab/hs")
        self.assert_rejected_without_network(
            "http://192.168.10.2:1080@8.8.8.8:1080/razrab/hs"
        )

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True,
        ONE_C_HTTP_ALLOWED_ORIGINS=[
            VPN_ORIGIN,
            "ftp://192.168.10.2:1080",
            "ws://192.168.10.2:1080",
        ],
    )
    def test_other_schemes_rejected(self):
        self.assert_rejected_without_network("ftp://192.168.10.2:1080/razrab/hs")
        self.assert_rejected_without_network("ws://192.168.10.2:1080/razrab/hs")
        self.assert_rejected_without_network("file://192.168.10.2:1080/razrab/hs")

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True, ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN]
    )
    def test_port_substitution_and_prefix_tricks_rejected(self):
        for base in (
            "http://192.168.10.2/razrab/hs",
            "http://192.168.10.2:80/razrab/hs",
            "http://192.168.10.2:1081/razrab/hs",
            "http://192.168.10.2:10800/razrab/hs",
            "http://192.168.10.2:1080.evil.test/razrab/hs",
            "http://192.168.10.20:1080/razrab/hs",
            "http://192.168.10.2:abc/razrab/hs",
        ):
            with self.subTest(base=base):
                self.assert_rejected_without_network(base)


class OneCRedirectHandlerTests(SimpleTestCase):
    def _redirect(self, method: str, newurl: str):
        handler = _SameHostRedirectHandler("192.168.10.2:1080", "http")
        req = urllib.request.Request(
            f"{VPN_BASE}/x", method=method, data=b"{}" if method == "POST" else None
        )
        return handler.redirect_request(req, None, 302, "Found", {}, newurl)

    def test_post_redirect_blocked_even_same_origin(self):
        with self.assertRaises(urllib.error.URLError):
            self._redirect("POST", f"{VPN_BASE}/y")

    def test_redirect_to_other_host_blocked(self):
        with self.assertRaises(urllib.error.URLError):
            self._redirect("GET", "http://192.168.10.3:1080/razrab/hs/y")

    def test_redirect_to_other_scheme_blocked(self):
        with self.assertRaises(urllib.error.URLError):
            self._redirect("GET", "https://192.168.10.2:1080/razrab/hs/y")

    def test_same_origin_get_redirect_allowed(self):
        new_req = self._redirect("GET", f"{VPN_BASE}/y")
        self.assertEqual(new_req.full_url, f"{VPN_BASE}/y")

    @override_settings(
        ONE_C_ALLOW_HTTP_OVER_VPN=True, ONE_C_HTTP_ALLOWED_ORIGINS=[VPN_ORIGIN]
    )
    def test_http_open_uses_same_host_redirect_guard(self):
        client = _client(VPN_BASE)
        with patch("integrations.onec.client.urllib.request.build_opener") as build:
            client._http_open(
                urllib.request.Request(f"{VPN_BASE}/x", method="POST", data=b"{}")
            )
        handler = build.call_args.args[0]
        self.assertIsInstance(handler, _SameHostRedirectHandler)
        self.assertEqual(handler._allowed, "192.168.10.2:1080")
        self.assertEqual(handler._scheme, "http")
