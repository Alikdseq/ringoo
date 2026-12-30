"""
Админ-панель заказов (задача 1.5.6).
"""

import csv
from io import StringIO

from django.contrib import admin
from django.http import HttpResponse

from apps.audit.services import log_admin_action

from .models import ManagerRating, OneCInboundEvent, OneCOperation, Order, OrderItem


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    fields = (
        "product",
        "product_title",
        "product_sku",
        "onec_product_code",
        "onec_series_id",
        "source_store",
        "quantity",
        "price",
        "item_total",
    )
    readonly_fields = ("item_total", "onec_product_code", "onec_series_id", "source_store")
    raw_id_fields = ("product",)


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        "order_number",
        "full_name",
        "phone",
        "total_amount",
        "status",
        "transfer_state",
        "onec_sync_status",
        "delivery_type",
        "payment_type",
        "payment_status",
        "settlement_receipt_status",
        "created_at",
    )
    list_filter = (
        "status",
        "transfer_state",
        "payment_type",
        "delivery_type",
        "onec_sync_status",
        "created_at",
    )
    search_fields = (
        "phone",
        "full_name",
        "order_number",
        "onec_client_id",
        "onec_document_id",
    )
    readonly_fields = (
        "id",
        "order_number",
        "created_at",
        "updated_at",
        "confirmation_email_sent_at",
        # Stage 5: перемещение только через confirm-arrival, не через форму Admin.
        "transfer_state",
        "transfer_arrived_at",
        "ready_notified_at",
        "onec_client_id",
        "onec_warehouse_id",
        "onec_document_id",
        "onec_document_number",
        "onec_document_type",
        "onec_order_document_id",
        "onec_paid",
        "onec_posted",
        "onec_sync_status",
        "onec_last_error",
        "onec_synced_at",
        "onec_sync_attempts",
        "onec_sync_claim",
        "onec_payload_snapshot",
        "cancel_request_status",
    )
    inlines = [OrderItemInline]
    actions = ["action_set_status_confirmed", "action_export_csv"]

    @admin.display(description="Второй чек")
    def settlement_receipt_status(self, obj: Order) -> str:
        receipt = getattr(obj, "settlement_receipt", None)
        if receipt is None:
            if obj.status == Order.STATUS_CLOSED and obj.closure_result == Order.CLOSURE_COMPLETED:
                if obj.payment_type == Order.PAYMENT_ONLINE and obj.payment_status == Order.PAYMENT_STATUS_PAID:
                    return "нет"
            return "—"
        return receipt.status

    def save_model(self, request, obj, form, change):
        from django.contrib import messages

        from apps.orders.services import OrderCancelError
        from apps.orders.services.transitions import (
            OrderTransitionError,
            transition_order_status,
        )

        old_status = None
        if change and obj.pk:
            # Защита от подмены transfer_* в POST: восстанавливаем из БД.
            persisted = (
                Order.objects.filter(pk=obj.pk)
                .values("status", "transfer_state", "transfer_arrived_at", "ready_notified_at")
                .first()
            )
            if persisted:
                old_status = persisted["status"]
                obj.transfer_state = persisted["transfer_state"]
                obj.transfer_arrived_at = persisted["transfer_arrived_at"]
                obj.ready_notified_at = persisted["ready_notified_at"]

        # INT-001/002: любая смена статуса — через FSM (cancel → release + 1С).
        if change and old_status is not None and obj.status != old_status:
            desired = obj.status
            obj.status = old_status
            super().save_model(request, obj, form, change)
            try:
                locked = transition_order_status(
                    obj,
                    desired,
                    reason="django_admin_status",
                    allow_paid_cancel=False,
                )
            except (OrderTransitionError, OrderCancelError) as exc:
                messages.error(request, getattr(exc, "message", str(exc)))
                return
            if locked.cancel_request_status == Order.CANCEL_REQUEST_PENDING:
                messages.warning(request, "Отмена отправлена в 1С: заказ закроется после подтверждения 1С.")
            obj.status = locked.status
            log_admin_action(
                request,
                action="order_status_changed",
                model_name="orders.Order",
                object_id=str(obj.pk),
                object_repr=obj.order_number,
                changes={"status": {"old": old_status, "new": locked.status}},
            )
            return

        super().save_model(request, obj, form, change)

    @admin.action(description="Перевести в «В обработке»")
    def action_set_status_confirmed(self, request, queryset):
        from django.contrib import messages

        from apps.orders.services import OrderCancelError
        from apps.orders.services.transitions import (
            OrderTransitionError,
            transition_order_status,
        )

        ok = 0
        skipped = 0
        errors = []
        for order in queryset.iterator():
            try:
                locked = transition_order_status(
                    order,
                    Order.STATUS_PROCESSING,
                    reason="django_admin_bulk_processing",
                )
                if locked.status == Order.STATUS_PROCESSING:
                    ok += 1
                else:
                    skipped += 1
            except (OrderTransitionError, OrderCancelError) as exc:
                skipped += 1
                if len(errors) < 5:
                    errors.append(f"{order.order_number}: {getattr(exc, 'message', exc)}")

        log_admin_action(
            request,
            action="order_bulk_status_processing",
            model_name="orders.Order",
            object_id="",
            object_repr=f"ok={ok} skipped={skipped}",
            changes={
                "status": Order.STATUS_PROCESSING,
                "ok": ok,
                "skipped": skipped,
            },
        )
        msg = f"В обработке: {ok}. Пропущено/отклонено: {skipped}."
        if errors:
            msg += " " + "; ".join(errors)
        level = messages.WARNING if skipped else messages.SUCCESS
        self.message_user(request, msg, level=level)

    @admin.action(description="Экспорт в CSV")
    def action_export_csv(self, request, queryset):
        log_admin_action(
            request,
            action="order_export_csv",
            model_name="orders.Order",
            object_id="",
            object_repr=f"export {queryset.count()} orders",
            changes={"count": queryset.count()},
        )
        buf = StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "order_number",
                "full_name",
                "phone",
                "email",
                "status",
                "total_amount",
                "delivery_type",
                "payment_type",
                "created_at",
            ]
        )
        for order in queryset:
            writer.writerow(
                [
                    order.order_number,
                    order.full_name,
                    order.phone or "",
                    order.email or "",
                    order.status,
                    order.total_amount,
                    order.delivery_type,
                    order.payment_type,
                    order.created_at.isoformat() if order.created_at else "",
                ]
            )
        content = "\ufeff" + buf.getvalue()
        response = HttpResponse(content, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = "attachment; filename=orders.csv"
        return response


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ("order", "product_title", "product_sku", "quantity", "price", "item_total")
    list_filter = ("order__status",)
    search_fields = ("product_title", "product_sku", "order__order_number")
    raw_id_fields = ("order", "product")


@admin.register(ManagerRating)
class ManagerRatingAdmin(admin.ModelAdmin):
    list_display = (
        "order",
        "manager",
        "store_name",
        "rating",
        "comment_preview",
        "created_at",
    )
    list_filter = ("rating", "created_at", "manager__store")
    search_fields = (
        "order__order_number",
        "comment",
        "manager__name",
        "order__full_name",
        "order__phone",
    )
    raw_id_fields = ("order", "manager")
    readonly_fields = ("created_at",)
    date_hierarchy = "created_at"

    @admin.display(description="Магазин")
    def store_name(self, obj):
        if obj.manager_id and obj.manager.store_id:
            return obj.manager.store.name
        if obj.order_id and obj.order.store_id:
            return obj.order.store.name
        return "—"

    @admin.display(description="Комментарий")
    def comment_preview(self, obj):
        text = (obj.comment or "").strip()
        if not text:
            return "—"
        return text if len(text) <= 80 else text[:77] + "…"


@admin.register(OneCInboundEvent)
class OneCInboundEventAdmin(admin.ModelAdmin):
    list_display = (
        "event_id",
        "order_number",
        "event_type",
        "status_received",
        "processing_result",
        "created_at",
    )
    list_filter = ("processing_result", "event_type", "created_at")
    search_fields = ("event_id", "order_number", "error_code")
    readonly_fields = (
        "id",
        "event_id",
        "order",
        "order_number",
        "event_type",
        "status_received",
        "result_received",
        "payment_status_received",
        "processing_result",
        "error_code",
        "error_message",
        "payload_summary",
        "occurred_at",
        "created_at",
    )
    ordering = ("-created_at",)


@admin.register(OneCOperation)
class OneCOperationAdmin(admin.ModelAdmin):
    """Журнал обмена с 1С: только просмотр и решения после сверки в 1С."""

    list_display = (
        "kind",
        "order",
        "user",
        "status",
        "attempts",
        "ambiguous",
        "last_http_status",
        "last_error_code",
        "next_attempt_at",
        "created_at",
    )
    list_filter = ("kind", "status", "ambiguous", "last_error_code")
    search_fields = ("business_key", "order__order_number", "last_error_code")
    raw_id_fields = ("order", "user")
    readonly_fields = [f.name for f in OneCOperation._meta.fields]
    ordering = ("-created_at",)
    actions = ["action_reopen", "action_mark_resolved"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description="Повторить сохранённый запрос без изменений (после сверки в 1С)")
    def action_reopen(self, request, queryset):
        from integrations.onec.operations import reopen_operation

        done = 0
        for op in queryset.exclude(status__in=(OneCOperation.STATUS_SUCCEEDED, OneCOperation.STATUS_IN_PROGRESS)):
            reopen_operation(op, note=f"admin:{request.user.pk}")
            done += 1
            log_admin_action(
                request,
                action="onec_operation_reopened",
                model_name="orders.OneCOperation",
                object_id=str(op.pk),
                object_repr=op.business_key,
                changes={},
            )
        self.message_user(request, f"Возвращено в очередь: {done}")

    @admin.action(description="Закрыть как решённую вручную в 1С (без отправки)")
    def action_mark_resolved(self, request, queryset):
        from integrations.onec.operations import resolve_operation_manually

        qs = queryset.filter(
            status__in=(OneCOperation.STATUS_ATTENTION, OneCOperation.STATUS_REJECTED, OneCOperation.STATUS_FAILED)
        )
        done = 0
        for op in qs:
            if not resolve_operation_manually(op.pk):
                continue
            done += 1
            log_admin_action(
                request,
                action="onec_operation_resolved",
                model_name="orders.OneCOperation",
                object_id=str(op.pk),
                object_repr=op.business_key,
                changes={"status": {"old": op.status, "new": OneCOperation.STATUS_SKIPPED}},
            )
        self.message_user(request, f"Закрыто вручную: {done}")
