"""Admin API: Заказы — список, детали, PATCH статуса и экспорт."""

import csv
from io import StringIO

from django.db.models import Q
from django.http import HttpResponse
from django.utils.dateparse import parse_date

from rest_framework import serializers, status
from rest_framework.generics import ListAPIView, RetrieveUpdateAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import log_admin_action
from apps.orders.models import Order
from apps.orders.serializers import OrderSerializer

from ..permissions import RINGOO_GROUP_ORDERS, admin_permissions


class OrderAdminPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


def _admin_orders_queryset(request):
    """Общие фильтры списка/экспорта заказов для admin_api."""
    qs = (
        Order.objects.filter(admin_deleted_at__isnull=True)
        .select_related("store")
        .prefetch_related("items__source_store", "manager_rating", "payments")
        .order_by("-created_at")
    )

    status_filter = (request.GET.get("status") or "").strip()
    if status_filter:
        qs = qs.filter(status=status_filter)

    delivery_type = (request.GET.get("delivery_type") or "").strip()
    if delivery_type:
        qs = qs.filter(delivery_type=delivery_type)

    payment_type = (request.GET.get("payment_type") or "").strip()
    if payment_type:
        qs = qs.filter(payment_type=payment_type)

    date_from = (request.GET.get("date_from") or "").strip()
    if date_from:
        d_from = parse_date(date_from)
        if d_from:
            qs = qs.filter(created_at__date__gte=d_from)

    date_to = (request.GET.get("date_to") or "").strip()
    if date_to:
        d_to = parse_date(date_to)
        if d_to:
            qs = qs.filter(created_at__date__lte=d_to)

    search = (request.GET.get("search") or "").strip()
    if search:
        qs = qs.filter(Q(order_number__icontains=search) | Q(phone__icontains=search) | Q(full_name__icontains=search))

    ordering = (request.GET.get("ordering") or "").strip()
    if ordering == "created_at":
        qs = qs.order_by("created_at")
    else:
        qs = qs.order_by("-created_at")
    return qs


class OrderAdminUpdateSerializer(serializers.ModelSerializer):
    """
    Админка: status (+ closure_result для closed).

    status объявлен CharField: Model ChoiceField отклонял алиасы
    cancelled/completed до validate(), хотя FSM их нормализует в closed+result.
    """

    status = serializers.CharField(required=False)
    closure_result = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    class Meta:
        model = Order
        fields = ("status", "closure_result")

    def validate(self, attrs):
        instance = getattr(self, "instance", None)
        if not instance:
            return attrs
        new_status = attrs.get("status", instance.status)
        closure = attrs.get("closure_result", instance.closure_result)
        if closure == "":
            closure = None
            attrs["closure_result"] = None
        if new_status in ("cancelled", "completed"):
            # Совместимость со старым UI / PATCH {"status": "cancelled"}
            attrs["status"] = Order.STATUS_CLOSED
            attrs["closure_result"] = Order.CLOSURE_CANCELLED if new_status == "cancelled" else Order.CLOSURE_COMPLETED
            new_status = Order.STATUS_CLOSED
            closure = attrs["closure_result"]
        elif new_status in ("confirmed", "in_progress"):
            attrs["status"] = Order.STATUS_PROCESSING
            new_status = Order.STATUS_PROCESSING
            attrs["closure_result"] = None
            closure = None
        allowed_status = {
            Order.STATUS_NEW,
            Order.STATUS_PROCESSING,
            Order.STATUS_READY,
            Order.STATUS_CLOSED,
        }
        if new_status not in allowed_status:
            raise serializers.ValidationError({"status": f"Недопустимый статус: {new_status}."})
        if closure is not None and closure not in (
            Order.CLOSURE_COMPLETED,
            Order.CLOSURE_CANCELLED,
        ):
            raise serializers.ValidationError({"closure_result": "Допустимо: completed|cancelled."})
        if new_status == Order.STATUS_CLOSED and not closure:
            raise serializers.ValidationError({"closure_result": "Обязателен для status=closed."})
        if new_status == instance.status and (new_status != Order.STATUS_CLOSED or closure == instance.closure_result):
            return attrs
        from apps.orders.services.transitions import allowed_targets

        if new_status not in allowed_targets(instance.status) and new_status != instance.status:
            raise serializers.ValidationError({"status": "Недопустимый переход статуса."})
        return attrs


class OrderAdminListView(ListAPIView):
    """
    GET /api/v1/admin/orders/ — список всех заказов (SEC-001: вместо staff-bypass
    на customer /api/v1/orders/).
    """

    permission_classes = admin_permissions(RINGOO_GROUP_ORDERS)
    serializer_class = OrderSerializer
    pagination_class = OrderAdminPagination

    def get_queryset(self):
        return _admin_orders_queryset(self.request)


class OrderAdminUpdateView(RetrieveUpdateAPIView):
    """
    GET /api/v1/admin/orders/{id}/ — детали заказа.
    PATCH /api/v1/admin/orders/{id}/ — смена статуса.
    DELETE /api/v1/admin/orders/{id}/ — soft-delete (скрытие без каскада платежей).
    SEC-003: переход в cancelled идёт через cancel_order_and_release_stock.
    """

    permission_classes = admin_permissions(RINGOO_GROUP_ORDERS)
    queryset = (
        Order.objects.filter(admin_deleted_at__isnull=True)
        .select_related("store")
        .prefetch_related("items__source_store", "payments", "manager_rating")
    )
    http_method_names = ["get", "patch", "delete", "head", "options"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"

    def get_serializer_class(self):
        if self.request.method == "GET":
            return OrderSerializer
        return OrderAdminUpdateSerializer

    def delete(self, request, *args, **kwargs):
        """
        Безопасное скрытие заказа из админки.
        Не удаляет Payment/Refund/ReturnRequest. Для активного неоплаченного —
        сначала отмена со снятием резерва; для оплаченного активного — отказ.
        """
        from django.utils import timezone

        from apps.orders.services import OrderCancelError, cancel_order_and_release_stock

        instance = self.get_object()
        if instance.admin_deleted_at:
            return Response(status=status.HTTP_204_NO_CONTENT)

        # Активный (не closed) — сначала отмена со снятием резерва; оплаченный активный → отказ.
        if instance.status != Order.STATUS_CLOSED and not instance.is_cancelled():
            try:
                instance = cancel_order_and_release_stock(
                    instance,
                    reason="admin_soft_delete",
                    allow_paid=False,
                )
            except OrderCancelError as exc:
                return Response(
                    {
                        "detail": getattr(exc, "message", str(exc)),
                        "code": getattr(exc, "code", "order_delete_forbidden"),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if instance.cancel_request_status == Order.CANCEL_REQUEST_PENDING:
                # Заказ не скрываем, пока 1С не подтвердит отмену (иначе отказ 1С потеряется).
                return Response(
                    {
                        "detail": "Отмена отправлена в 1С. Заказ можно будет скрыть после подтверждения.",
                        "code": "cancel_pending",
                    },
                    status=status.HTTP_202_ACCEPTED,
                )

        instance.admin_deleted_at = timezone.now()
        instance.save(update_fields=["admin_deleted_at", "updated_at"])
        log_admin_action(
            request,
            action="order_soft_delete",
            model_name="orders.Order",
            object_id=str(instance.pk),
            object_repr=instance.order_number,
            changes={"admin_deleted_at": {"old": None, "new": str(instance.admin_deleted_at)}},
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    def patch(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", True)
        instance = self.get_object()
        old_status = instance.status
        serializer = OrderAdminUpdateSerializer(
            instance,
            data=request.data,
            partial=partial,
        )
        serializer.is_valid(raise_exception=True)
        new_status = serializer.validated_data.get("status", old_status)
        closure_result = serializer.validated_data.get("closure_result", instance.closure_result)

        from apps.orders.services import OrderCancelError
        from apps.orders.services.transitions import (
            OrderTransitionError,
            transition_order_status,
        )

        try:
            instance = transition_order_status(
                instance,
                new_status,
                closure_result=closure_result,
                reason="admin_api_status",
                allow_paid_cancel=False,
            )
        except (OrderTransitionError, OrderCancelError) as exc:
            return Response(
                {
                    "detail": getattr(exc, "message", str(exc)),
                    "code": getattr(exc, "code", "invalid_transition"),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        log_admin_action(
            request,
            action="order_status_change",
            model_name="orders.Order",
            object_id=str(instance.pk),
            object_repr=instance.order_number,
            changes={"status": {"old": old_status, "new": instance.status}},
        )
        return Response(OrderSerializer(instance).data)


class OrderAdminConfirmArrivalView(APIView):
    """
    POST /api/v1/admin/orders/{id}/confirm-arrival/
    Подтверждение прибытия товара со внутреннего склада в магазин выдачи.
    Не переводит заказ в ready и не шлёт уведомление покупателю.
    """

    permission_classes = admin_permissions(RINGOO_GROUP_ORDERS)

    def post(self, request, pk):
        from apps.orders.services import TransferConfirmError, confirm_order_transfer_arrival

        try:
            order = Order.objects.get(pk=pk, admin_deleted_at__isnull=True)
        except Order.DoesNotExist:
            return Response({"detail": "Заказ не найден."}, status=status.HTTP_404_NOT_FOUND)

        old_state = order.transfer_state
        try:
            updated = confirm_order_transfer_arrival(order)
        except TransferConfirmError as exc:
            return Response(
                {"detail": exc.message, "code": exc.code},
                status=status.HTTP_400_BAD_REQUEST,
            )
        log_admin_action(
            request,
            action="order_confirm_transfer_arrival",
            model_name="orders.Order",
            object_id=str(updated.pk),
            object_repr=updated.order_number,
            changes={
                "transfer_state": {
                    "old": old_state,
                    "new": updated.transfer_state,
                }
            },
        )
        return Response(OrderSerializer(updated).data)


class OrderAdminExportView(APIView):
    """
    GET /api/v1/admin/orders/export/ — экспорт заказов в CSV по фильтрам.
    CSV легко открывается в Excel с русскими заголовками.
    """

    permission_classes = admin_permissions(RINGOO_GROUP_ORDERS)

    def get(self, request):
        qs = _admin_orders_queryset(request)

        status_labels = {
            "new": "Новый заказ",
            "processing": "В обработке",
            "ready": "Готов",
            "closed": "Завершён",
            "confirmed": "В обработке",
            "in_progress": "В обработке",
            "completed": "Получен",
            "cancelled": "Отменён",
        }
        delivery_labels = {
            Order.DELIVERY_PICKUP: "Самовывоз",
            Order.DELIVERY_DELIVERY: "Доставка",
        }
        payment_labels = {
            Order.PAYMENT_CASH: "Наличными",
            Order.PAYMENT_CARD_ON_DELIVERY: "Картой при получении",
            Order.PAYMENT_BANK_TRANSFER: "Банковский перевод",
            Order.PAYMENT_ONLINE: "Онлайн",
        }

        header = [
            "Номер заказа",
            "ФИО",
            "Телефон",
            "Email",
            "Статус",
            "Сумма заказа, ₽",
            "Тип доставки",
            "Способ оплаты",
            "Списано бонусов, ₽",
            "Начислено бонусов, ₽",
            "Комментарий клиента",
            "Создан",
        ]

        buf = StringIO()
        writer = csv.writer(buf, delimiter=";")
        writer.writerow(header)

        for order in qs:
            created = order.created_at.strftime("%d.%m.%Y %H:%M:%S") if order.created_at else ""
            writer.writerow(
                [
                    order.order_number,
                    order.full_name,
                    order.phone or "",
                    order.email or "",
                    status_labels.get(order.status, order.status),
                    str(order.total_amount),
                    delivery_labels.get(order.delivery_type, order.delivery_type),
                    payment_labels.get(order.payment_type, order.payment_type),
                    str(order.bonus_used),
                    str(order.bonus_earned),
                    (order.comment or "").replace("\r", " ").replace("\n", " ").strip(),
                    created,
                ]
            )

        content = "\ufeff" + buf.getvalue()
        response = HttpResponse(content, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="orders.csv"'
        return response
