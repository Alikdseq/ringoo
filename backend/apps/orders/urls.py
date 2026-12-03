"""
URL-маршруты заказов.
"""

from django.urls import path

from apps.payments.views import OrderPaymentStatusView, OrderPayView

from . import views

app_name = "orders"

urlpatterns = [
    path("", views.OrderListCreateView.as_view(), name="order-list-create"),
    path("track/", views.OrderTrackView.as_view(), name="order-track"),
    path("status/", views.OrderStatusView.as_view(), name="order-status"),
    path("rate/", views.OrderRateView.as_view(), name="order-rate"),
    path(
        "product-rate/",
        views.OrderProductRateView.as_view(),
        name="order-product-rate",
    ),
    path(
        "ratings-summary/",
        views.ManagerRatingSummaryView.as_view(),
        name="ratings-summary",
    ),
    path(
        "guest-access/recover/",
        views.GuestAccessRecoverRequestView.as_view(),
        name="guest-access-recover",
    ),
    path(
        "guest-access/recover/confirm/",
        views.GuestAccessRecoverConfirmView.as_view(),
        name="guest-access-recover-confirm",
    ),
    path("<uuid:pk>/reorder/", views.OrderReorderView.as_view(), name="order-reorder"),
    path("<uuid:pk>/cancel/", views.OrderCancelView.as_view(), name="order-cancel"),
    path("<uuid:pk>/pay/", OrderPayView.as_view(), name="order-pay"),
    path(
        "<uuid:pk>/payment/",
        OrderPaymentStatusView.as_view(),
        name="order-payment-status",
    ),
    path("<uuid:pk>/", views.OrderDetailView.as_view(), name="order-detail"),
]
