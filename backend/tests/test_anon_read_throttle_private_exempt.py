"""SSR hop из Docker-сети не должен упираться в anon_read throttle."""

from __future__ import annotations

from types import SimpleNamespace

from django.test import RequestFactory, SimpleTestCase, override_settings

from config.throttling import AnonReadRateThrottle, _ip_is_private


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "anon-read-private-exempt",
        }
    },
    REST_FRAMEWORK={
        "DEFAULT_THROTTLE_RATES": {
            "anon_read": "1/hour",
            "anon": "100/hour",
            "user": "1000/hour",
        }
    },
)
class AnonReadPrivateNetworkExemptTests(SimpleTestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.factory = RequestFactory()
        self.throttle = AnonReadRateThrottle()

    def test_private_ip_helper(self):
        self.assertTrue(_ip_is_private("172.18.0.4"))
        self.assertTrue(_ip_is_private("10.0.0.2"))
        self.assertFalse(_ip_is_private("8.8.8.8"))
        self.assertFalse(_ip_is_private("not-an-ip"))

    def test_private_remote_addr_always_allowed(self):
        req = self.factory.get("/api/v1/products/products/demo/")
        req.META["REMOTE_ADDR"] = "172.18.0.4"
        self.assertTrue(self.throttle.allow_request(req, view=None))
        # Второй запрос при лимите 1/hour тоже проходит — exempt.
        self.assertTrue(self.throttle.allow_request(req, view=None))

    def test_public_remote_addr_still_throttled(self):
        req = self.factory.get("/api/v1/products/products/demo/")
        req.META["REMOTE_ADDR"] = "8.8.8.8"
        req.user = SimpleNamespace(is_authenticated=False)
        self.assertTrue(self.throttle.allow_request(req, view=None))
        self.assertFalse(self.throttle.allow_request(req, view=None))
