"""
Ручное решение по ОДНОМУ заказу после сверки в 1С (операция в needs_attention /
rejected / failed). Повторяет сохранённый снимок JSON без изменений (тот же orderId,
дата, paid, строки и reserveAllocations). Без --confirm ничего не делает.

Временные сбои, тайм-ауты и перезапуски сюда не относятся — их журнал операций
восстанавливает сам.

  python manage.py onec_order_retry --order-number R-000123
  python manage.py onec_order_retry --order-number R-000123 --confirm
  python manage.py onec_order_retry --order-number R-000123 --cancel --confirm
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from apps.orders.models import OneCOperation, Order
from integrations.onec.operations import cancel_key, create_key
from integrations.onec.orders import (
    OneCOrderSyncError,
    cancel_order_in_onec,
    original_paid_for_order,
    sync_order_to_onec,
)


class Command(BaseCommand):
    help = "Повтор отправки/отмены одного заказа в 1С по сохранённому JSON (после ручной сверки)"

    def add_arguments(self, parser):
        parser.add_argument("--order-number", required=True)
        parser.add_argument("--cancel", action="store_true", help="Повторить отмену, а не создание")
        parser.add_argument("--confirm", action="store_true", help="Без флага — только проверка")

    def handle(self, *args, **options):
        order = Order.objects.filter(order_number=options["order_number"]).first()
        if order is None:
            raise CommandError("Заказ не найден")
        snapshot = order.onec_payload_snapshot or {}
        if not snapshot:
            raise CommandError("Заказ ещё не отправлялся в 1С — ручной повтор не применяется")
        if not isinstance(snapshot.get("paid"), bool):
            raise CommandError("Снимок до контракта v2 (без paid) — только ручная сверка с 1С")
        key = cancel_key(order.pk) if options["cancel"] else create_key(order.pk)
        op = OneCOperation.objects.filter(business_key=key).first()
        if op is not None and op.status == OneCOperation.STATUS_IN_PROGRESS:
            raise CommandError("Операция уже выполняется (активная аренда)")
        if options["cancel"]:
            if not order.is_cancelled() and order.cancel_request_status == Order.CANCEL_REQUEST_NONE:
                raise CommandError("Отмена заказа не запрошена")
        elif order.is_cancelled() or order.onec_sync_status == Order.ONEC_SYNC_CANCELLED:
            raise CommandError("Отменённый заказ не создаётся в 1С повторно")

        paid = original_paid_for_order(order)
        action = "cancel" if options["cancel"] else "create"
        self.stdout.write(
            f"order={order.order_number} status_1c={order.onec_sync_status} action={action} "
            f"orderId={snapshot.get('orderId')} paid={paid} operation={op.status if op else '-'}"
        )
        if not options["confirm"]:
            self.stdout.write("Проверка пройдена. Для отправки добавьте --confirm.")
            return
        try:
            if options["cancel"]:
                result = cancel_order_in_onec(order.pk, force=True)
            else:
                result = sync_order_to_onec(order.pk, paid=bool(paid), force=True)
        except OneCOrderSyncError as exc:
            raise CommandError(f"1С: {exc}") from exc
        self.stdout.write(str(result))
