"""
URL-маршруты каталога (категории и товары).
"""

from django.urls import path

from apps.stores import views as stores_views

from . import views

app_name = "products"

urlpatterns = [
    path("categories/", views.CategoryViewSet.as_view({"get": "list"}), name="category-list"),
    path(
        "categories/<str:pk>/",
        views.CategoryViewSet.as_view({"get": "retrieve"}),
        name="category-detail",
    ),
    path("products/", views.ProductListView.as_view(), name="product-list"),
    path("products/brands/", views.ProductBrandsListView.as_view(), name="product-brands"),
    path(
        "products/product-models/",
        views.ProductModelsListView.as_view(),
        name="product-models",
    ),
    path(
        "products/autocomplete/",
        views.ProductAutocompleteView.as_view(),
        name="product-autocomplete",
    ),
    path(
        "products/analytics/events/",
        views.CatalogEventTrackView.as_view(),
        name="catalog-event-track",
    ),
    path(
        "products/home/popular-now/",
        views.HomePopularNowView.as_view(),
        name="home-popular-now",
    ),
    path(
        "products/home/todays/",
        views.HomeTodaysProductsView.as_view(),
        name="home-todays",
    ),
    path(
        "products/<slug:slug>/",
        views.ProductDetailView.as_view(),
        name="product-detail",
    ),
    path(
        "products/<uuid:pk>/stock/",
        stores_views.ProductStockView.as_view(),
        name="product-stock",
    ),
]
