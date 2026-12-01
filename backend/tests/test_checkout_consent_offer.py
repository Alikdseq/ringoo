"""Блок 6.4: обязательный consent_offer при создании заказа."""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.products.models import Category, Product
from apps.stores.models import Stock, Store
from apps.users.models import ConsentRecord


class CheckoutConsentOfferTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.store = Store.objects.create(
            name="Test Store",
            slug="test-store-consent",
            city="City",
            address="Addr",
            is_active=True,
        )
        self.category = Category.objects.create(
            title="Phones",
            slug="phones-consent-offer",
        )
        self.product = Product.objects.create(
            title="Phone",
            slug="phone-consent-offer",
            category=self.category,
            price=Decimal("1000.00"),
            is_active=True,
        )
        Stock.objects.create(
            product=self.product,
            store=self.store,
            quantity=5,
            reserved_quantity=0,
            onec_series_id="",
        )

    def _payload(self, **overrides):
        data = {
            "from_cart": False,
            "full_name": "Иван Иванов",
            "phone": "+79001234567",
            "email": None,
            "delivery_type": "pickup",
            "delivery_address": {},
            "store": str(self.store.id),
            "payment_type": "cash",
            "items": [{"product_id": str(self.product.id), "quantity": 1}],
            "total_amount": "1000.00",
            "delivery_cost": "0",
            "bonus_used": "0",
            "consent_personal_data": True,
            "consent_offer": True,
            "consent_marketing": False,
        }
        data.update(overrides)
        return data

    def test_rejects_missing_offer_consent(self):
        payload = self._payload()
        del payload["consent_offer"]
        resp = self.client.post("/api/v1/orders/", payload, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_rejects_false_offer_consent(self):
        resp = self.client.post(
            "/api/v1/orders/", self._payload(consent_offer=False), format="json"
        )
        self.assertEqual(resp.status_code, 400)

    def test_records_offer_consent(self):
        resp = self.client.post("/api/v1/orders/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(
            ConsentRecord.objects.filter(consent_type=ConsentRecord.TYPE_OFFER).exists()
        )
