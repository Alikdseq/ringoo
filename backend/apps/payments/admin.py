from django.contrib import admin

from .models import Payment, SettlementReceipt


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        "merchant_order_number",
        "order",
        "provider",
        "status",
        "amount",
        "currency",
        "external_payment_id",
        "is_test",
        "receipt_registration",
        "yookassa_receipt_id",
        "settlement_status",
        "paid_at",
        "created_at",
    )
    list_filter = ("status", "provider", "is_test", "created_at")
    search_fields = (
        "merchant_order_number",
        "sber_order_id",
        "yookassa_payment_id",
        "order__order_number",
        "error_message",
    )
    readonly_fields = (
        "id",
        "order",
        "provider",
        "status",
        "amount",
        "amount_kopecks",
        "currency",
        "merchant_order_number",
        "sber_order_id",
        "yookassa_payment_id",
        "is_test",
        "form_url",
        "sber_order_status",
        "action_code",
        "error_code",
        "register_response",
        "last_status_response",
        "paid_at",
        "callback_received_at",
        "last_status_checked_at",
        "receipt_registration",
        "yookassa_receipt_id",
        "receipt_snapshot",
        "created_at",
        "updated_at",
    )
    actions = ("mark_needs_review_ack",)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("order", "settlement_receipt")

    @admin.display(description="Второй чек")
    def settlement_status(self, obj: Payment) -> str:
        receipt = getattr(obj, "settlement_receipt", None)
        if receipt is None:
            return "—"
        return receipt.status

    @admin.display(description="ID платежа шлюза")
    def external_payment_id(self, obj: Payment) -> str:
        if obj.provider == Payment.PROVIDER_YOOKASSA:
            return obj.yookassa_payment_id or "—"
        return obj.sber_order_id or "—"

    @admin.action(description="Пометить needs_review как обработанный (failed)")
    def mark_needs_review_ack(self, request, queryset):
        updated = queryset.filter(status=Payment.STATUS_NEEDS_REVIEW).update(
            status=Payment.STATUS_FAILED,
            error_message="Сверка закрыта вручную в админке",
        )
        self.message_user(request, f"Обновлено: {updated}")


@admin.register(SettlementReceipt)
class SettlementReceiptAdmin(admin.ModelAdmin):
    list_display = (
        "order_number",
        "status",
        "external_status",
        "amount",
        "yookassa_payment_id",
        "yookassa_receipt_id",
        "attempts",
        "ambiguous",
        "last_error",
        "registered_at",
        "created_at",
    )
    list_filter = ("status", "ambiguous", "created_at")
    search_fields = (
        "order__order_number",
        "yookassa_payment_id",
        "yookassa_receipt_id",
        "idempotence_key",
        "onec_event_id",
        "last_error",
    )
    readonly_fields = (
        "id",
        "order",
        "payment",
        "yookassa_payment_id",
        "onec_event_id",
        "yookassa_receipt_id",
        "receipt_snapshot",
        "amount",
        "currency",
        "idempotence_key",
        "status",
        "external_status",
        "attempts",
        "sent_at",
        "registered_at",
        "next_attempt_at",
        "last_error",
        "error_code",
        "ambiguous",
        "created_at",
        "updated_at",
    )
    actions = ("recheck_or_retry",)

    @admin.display(description="Заказ")
    def order_number(self, obj: SettlementReceipt) -> str:
        return obj.order.order_number

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("order", "payment")

    @admin.action(description="Безопасно повторить или сверить второй чек")
    def recheck_or_retry(self, request, queryset):
        from apps.payments.settlement import send_settlement_receipt

        done = 0
        for receipt in queryset:
            if receipt.status == SettlementReceipt.STATUS_SUCCEEDED:
                continue
            # Тот же Idempotence-Key. Для ambiguous сначала только сверка внутри send.
            send_settlement_receipt(str(receipt.pk))
            done += 1
        self.message_user(request, f"Обработано: {done}")
