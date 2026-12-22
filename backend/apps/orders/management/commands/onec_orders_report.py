"""
Диагностика синхронизации заказов с 1С. Только чтение: ничего не отправляет,
не меняет заказы и не ставит задачи.

  python manage.py onec_orders_report
  python manage.py onec_orders_report --json --since 2027-01-10T00:00:00+03:00 --examples 10
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db.models import F, Q
from django.utils.dateparse import parse_datetime

from apps.orders.models import OneCOperation, Order
from apps.products.models import ProductColor
from apps.users.models import CustomUser
from integrations.onec.operations import operations_health

_CANCELLED_Q = Q(status=Order.STATUS_CLOSED, closure_result=Order.CLOSURE_CANCELLED) | Q(status=Order.STATUS_CANCELLED)


def _review_code(order) -> str:
    return (order.onec_last_error or "").split(":", 1)[0].strip() or "unknown"


class Command(BaseCommand):
    help = "Read-only report: состояние синхронизации заказов Ringoo ↔ 1С"

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="JSON output")
        parser.add_argument("--since", default="", help="Только заказы с created_at >= (ISO 8601)")
        parser.add_argument("--examples", type=int, default=5, help="Номеров заказов в примерах (по классу)")

    def handle(self, *args, **options):
        qs = Order.objects.all()
        if options["since"]:
            since = parse_datetime(options["since"])
            if since is None:
                raise CommandError("--since: неверный формат даты (ISO 8601)")
            qs = qs.filter(created_at__gte=since)
        limit = max(0, int(options["examples"]))
        classes: dict[str, list] = {
            "synced": [],
            "not_sent": [],
            "in_flight": [],
            "indeterminate_auto_recheck": [],
            "conflict_409": [],
            "manual_review": [],
            "error": [],
            "blocked": [],
            "cancelled_site_onec_cancel_unknown": [],
            "legacy_snapshot_without_paid": [],
        }
        review_codes: dict[str, int] = {}
        uncertain_orders = set(
            OneCOperation.objects.filter(status=OneCOperation.STATUS_UNCERTAIN, order__isnull=False).values_list(
                "order_id", flat=True
            )
        )

        rows = qs.only(
            "pk",
            "order_number",
            "status",
            "closure_result",
            "onec_sync_status",
            "onec_last_error",
            "onec_payload_snapshot",
        ).iterator()
        for order in rows:
            st = order.onec_sync_status
            snap = order.onec_payload_snapshot or {}
            number = order.order_number
            if snap and not isinstance(snap.get("paid"), bool):
                classes["legacy_snapshot_without_paid"].append(number)
            if order.is_cancelled() and snap and st != Order.ONEC_SYNC_CANCELLED:
                classes["cancelled_site_onec_cancel_unknown"].append(number)
            if st in (Order.ONEC_SYNC_SYNCED, Order.ONEC_SYNC_PAID, Order.ONEC_SYNC_CANCELLED):
                classes["synced"].append(number)
            elif st == Order.ONEC_SYNC_PENDING:
                key = "indeterminate_auto_recheck" if order.pk in uncertain_orders else "in_flight"
                classes[key].append(number)
            elif st == Order.ONEC_SYNC_PENDING_REVIEW:
                code = _review_code(order)
                review_codes[code] = review_codes.get(code, 0) + 1
                if code.endswith("http_409"):
                    classes["conflict_409"].append(number)
                else:
                    classes["manual_review"].append(number)
            elif st == Order.ONEC_SYNC_ERROR:
                classes["error"].append(number)
            elif st == Order.ONEC_SYNC_BLOCKED:
                classes["blocked"].append(number)
            elif not snap and not order.is_cancelled():
                classes["not_sent"].append(number)

        color_conflicts = (
            ProductColor.objects.filter(mapping_status="matched")
            .exclude(onec_code__isnull=True)
            .exclude(onec_code="")
            .exclude(product__onec_code__isnull=True)
            .exclude(product__onec_code="")
            .exclude(onec_code=F("product__onec_code"))
            .count()
        )
        users = CustomUser.objects.filter(Q(onec_partner_id__isnull=True) | Q(onec_partner_id=""))
        report = {
            "counts": {name: len(items) for name, items in classes.items()},
            "examples": {name: items[:limit] for name, items in classes.items() if items and limit},
            "pending_review_codes": review_codes,
            "matched_colors_code_differs_from_product": color_conflicts,
            "users_partner_pending_review": users.filter(
                onec_partner_status=CustomUser.ONEC_PARTNER_PENDING_REVIEW
            ).count(),
            "users_partner_error": users.filter(onec_partner_status=CustomUser.ONEC_PARTNER_ERROR).count(),
            "operations": operations_health(),
        }
        if options["json"]:
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
            return
        for name, count in report["counts"].items():
            line = f"{name}: {count}"
            if report["examples"].get(name):
                line += "  (" + ", ".join(report["examples"][name]) + ")"
            self.stdout.write(line)
        self.stdout.write(f"pending_review_codes: {review_codes}")
        self.stdout.write(f"matched_colors_code_differs_from_product: {color_conflicts}")
        self.stdout.write(f"users_partner_pending_review: {report['users_partner_pending_review']}")
        self.stdout.write(f"users_partner_error: {report['users_partner_error']}")
        self.stdout.write(f"operations: {json.dumps(report['operations'], ensure_ascii=False)}")
