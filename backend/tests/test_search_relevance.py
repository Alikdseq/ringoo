"""
Блок 3: приоритет поиска — совпадение в начале title раньше середины;
синонимы Samsung/Самсунг; autocomplete; явная сортировка по цене не ломается.
"""

from decimal import Decimal

from django.urls import reverse
from rest_framework.test import APITestCase

from apps.products.models import Category, Product


class SearchRelevanceAPITests(APITestCase):
    def setUp(self):
        self.cat = Category.objects.create(title="Кат", slug="cat-rel", is_active=True)
        self.case = Product.objects.create(
            title="Чехол для Samsung Galaxy",
            slug="case-samsung",
            price=Decimal("500.00"),
            category=self.cat,
            is_active=True,
        )
        self.glass = Product.objects.create(
            title="Защитное стекло Samsung",
            slug="glass-samsung",
            price=Decimal("300.00"),
            category=self.cat,
            is_active=True,
        )
        self.phone_a = Product.objects.create(
            title="Samsung Galaxy A56",
            slug="samsung-a56",
            price=Decimal("20000.00"),
            category=self.cat,
            is_active=True,
        )
        self.phone_s = Product.objects.create(
            title="Samsung Galaxy S26",
            slug="samsung-s26",
            price=Decimal("50000.00"),
            category=self.cat,
            is_active=True,
        )
        self.other = Product.objects.create(
            title="Xiaomi Redmi Note",
            slug="xiaomi-note",
            price=Decimal("15000.00"),
            category=self.cat,
            is_active=True,
        )

    def _slugs(self, params):
        url = reverse("api_v1:products:product-list")
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        return [p["slug"] for p in response.json()["results"]]

    def test_startswith_before_contains_latin(self):
        slugs = self._slugs({"search": "Samsung"})
        self.assertNotIn("xiaomi-note", slugs)
        start = [s for s in slugs if s.startswith("samsung-")]
        mid = [s for s in slugs if s in ("case-samsung", "glass-samsung")]
        self.assertEqual(set(start), {"samsung-a56", "samsung-s26"})
        self.assertEqual(set(mid), {"case-samsung", "glass-samsung"})
        self.assertLess(slugs.index("samsung-s26"), slugs.index("case-samsung"))
        self.assertLess(slugs.index("samsung-a56"), slugs.index("glass-samsung"))

    def test_russian_synonym_samsung(self):
        slugs = self._slugs({"search": "Самсунг"})
        self.assertIn("samsung-s26", slugs)
        self.assertLess(slugs.index("samsung-s26"), slugs.index("case-samsung"))

    def test_price_ordering_not_overridden(self):
        slugs = self._slugs({"search": "Samsung", "ordering": "price_asc"})
        self.assertEqual(slugs[0], "glass-samsung")
        self.assertEqual(slugs[-1], "samsung-s26")

    def test_autocomplete_ranks_startswith_first(self):
        url = reverse("api_v1:products:product-autocomplete")
        response = self.client.get(url, {"q": "Самсунг"})
        self.assertEqual(response.status_code, 200)
        titles = [row["title"] for row in response.json()]
        self.assertTrue(titles)
        self.assertTrue(titles[0].lower().startswith("samsung"))
        self.assertIn("Чехол для Samsung Galaxy", titles)
        self.assertLess(
            titles.index("Samsung Galaxy S26"),
            titles.index("Чехол для Samsung Galaxy"),
        )

    def test_no_results(self):
        slugs = self._slugs({"search": "zzz-нет-такого-товара"})
        self.assertEqual(slugs, [])
