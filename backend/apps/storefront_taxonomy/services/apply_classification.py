"""
Apply витринной классификации: Classifier → Assignment / Event / Run / Queue.

Не изменяет Product.category, цены, остатки, заказы, оплаты, пользователей.
Использует существующий Adapter + Classifier + Resolver без переписывания движка.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Sequence
from uuid import UUID

from django.db import transaction
from django.utils import timezone as dj_timezone

from apps.products.models import Product
from apps.storefront_taxonomy.adapters.orm import load_classification_bundle
from apps.storefront_taxonomy.engine.classifier import (
    ClassificationItemResult,
    ItemOutcome,
    classify_bundle,
)
from apps.storefront_taxonomy.engine.resolution_types import (
    ResolutionSource,
    ResolutionStatus,
)
from apps.storefront_taxonomy.models import (
    ClassificationEvent,
    ClassificationRule,
    ClassificationRun,
    ProductStorefrontAssignment,
    StorefrontCategory,
    UnmatchedProductQueue,
)


class ApplyClassificationError(Exception):
    """Критическая ошибка Apply."""


ASSIGNABLE = frozenset(
    {
        ResolutionStatus.MATCH.value,
        ResolutionStatus.OVERRIDE.value,
        ResolutionStatus.OVERRIDE_FALLBACK.value,
    }
)

QUEUE_STATUSES = frozenset(
    {
        ResolutionStatus.CONFLICT.value,
        ResolutionStatus.UNMATCHED.value,
        ResolutionStatus.NEEDS_REVIEW.value,
        "error",
    }
)


@dataclass
class ApplyCounters:
    assigned: int = 0
    updated: int = 0
    skipped: int = 0
    conflict: int = 0
    needs_review: int = 0
    unmatched: int = 0
    error: int = 0
    queued: int = 0
    protected_manual: int = 0
    missing_category: int = 0


@dataclass
class ApplyReport:
    dry_run: bool
    confirmed: bool
    run_id: str | None
    counters: ApplyCounters
    notes: list[str] = field(default_factory=list)
    item_samples: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        c = self.counters
        return {
            "dry_run": self.dry_run,
            "confirmed": self.confirmed,
            "run_id": self.run_id,
            "summary": {
                "assigned": c.assigned,
                "updated": c.updated,
                "skipped": c.skipped,
                "conflict": c.conflict,
                "needs_review": c.needs_review,
                "unmatched": c.unmatched,
                "error": c.error,
                "queued": c.queued,
                "protected_manual": c.protected_manual,
                "missing_category": c.missing_category,
            },
            "notes": self.notes,
            "item_samples": self.item_samples,
        }


def _classification_status(item: ClassificationItemResult) -> str:
    if item.outcome == ItemOutcome.ERROR or item.resolution is None:
        return "error"
    return item.resolution.status.value


def _assignment_source(status: str, resolution_source: str | None) -> str:
    if status == ResolutionStatus.OVERRIDE.value:
        return ProductStorefrontAssignment.SOURCE_OVERRIDE
    if status == ResolutionStatus.OVERRIDE_FALLBACK.value:
        return ProductStorefrontAssignment.SOURCE_OVERRIDE
    if resolution_source == ResolutionSource.LOCKED_OVERRIDE.value:
        return ProductStorefrontAssignment.SOURCE_OVERRIDE
    return ProductStorefrontAssignment.SOURCE_RULE


def _event_status_for_write(*, created: bool, updated: bool) -> str:
    if created:
        return ClassificationEvent.STATUS_ASSIGNED
    if updated:
        return ClassificationEvent.STATUS_UPDATED
    return ClassificationEvent.STATUS_SKIPPED


def _queue_reason(status: str, item: ClassificationItemResult) -> str:
    if item.resolution is not None and item.resolution.explanation:
        return f"{status}: {item.resolution.explanation}"
    if item.error_message:
        return f"{status}: {item.error_message}"
    return status


def run_storefront_apply(
    *,
    dry_run: bool = False,
    confirm: bool = False,
    product_ids: Sequence[UUID | str] | None = None,
    limit: int | None = None,
    trigger: str = ClassificationRun.TRIGGER_MANUAL,
    force_rollback: bool = False,
) -> ApplyReport:
    """
    Применяет классификацию к ProductStorefrontAssignment.

    Требования:
    - --confirm обязателен для записи (если не dry_run);
    - locked override / SOURCE_MANUAL не перезаписываются автоправилами;
    - CONFLICT/UNMATCHED/NEEDS_REVIEW/ERROR → UnmatchedProductQueue;
    - ClassificationRun + ClassificationEvent на каждый товар;
    - транзакция; force_rollback — для тестов отката.
    """
    if not dry_run and not confirm:
        raise ApplyClassificationError(
            "Массовое применение требует --confirm (или dry_run=True)."
        )

    counters = ApplyCounters()
    run_token = f"apply-{uuid.uuid4().hex[:16]}"
    report = ApplyReport(
        dry_run=dry_run,
        confirmed=confirm,
        run_id=None if dry_run else run_token,
        counters=counters,
    )
    report.notes.append(
        "Product.category / Category.onec_code / заказы / оплаты не изменяются."
    )

    ids: list[UUID | str] | None
    if product_ids is not None:
        ids = list(product_ids)
    elif limit is not None:
        ids = list(
            Product.objects.order_by("id").values_list("id", flat=True)[:limit]
        )
    else:
        ids = None

    bundle = load_classification_bundle(
        product_ids=ids,
        active_rules_only=True,
    )
    batch = classify_bundle(bundle)

    # Карты для записи
    category_ids = {
        str(c.id): c
        for c in StorefrontCategory.objects.all()
    }
    rules_by_id = {
        str(r.id): r
        for r in ClassificationRule.objects.all()
    }
    products_by_id = {
        str(p.id): p
        for p in Product.objects.filter(
            id__in=[UUID(pid) for pid in bundle.features_by_product_id.keys()]
        ).only("id", "category_id", "title")
    }
    existing_assignments = {
        str(a.product_id): a
        for a in ProductStorefrontAssignment.objects.filter(
            product_id__in=products_by_id.keys()
        )
    }

    def _process() -> ClassificationRun | None:
        run: ClassificationRun | None = None
        if not dry_run:
            run = ClassificationRun.objects.create(
                run_id=run_token,
                trigger=trigger,
                status=ClassificationRun.STATUS_RUNNING,
                started_at=dj_timezone.now(),
                stats={},
            )
            report.run_id = run.run_id

        for item in batch.items:
            status = _classification_status(item)
            product = products_by_id.get(item.product_id)
            if product is None:
                counters.error += 1
                counters.missing_category += 1
                report.item_samples.append(
                    {
                        "product_id": item.product_id,
                        "action": "error",
                        "reason": "product_missing",
                    }
                )
                continue

            resolution = item.resolution
            sample: dict[str, Any] = {
                "product_id": item.product_id,
                "status": status,
            }

            # --- Queue path ---
            if status in QUEUE_STATUSES:
                if status == ResolutionStatus.CONFLICT.value:
                    counters.conflict += 1
                    event_status = ClassificationEvent.STATUS_UNMATCHED
                elif status == ResolutionStatus.NEEDS_REVIEW.value:
                    counters.needs_review += 1
                    event_status = ClassificationEvent.STATUS_UNMATCHED
                elif status == "error":
                    counters.error += 1
                    event_status = ClassificationEvent.STATUS_ERROR
                else:
                    counters.unmatched += 1
                    event_status = ClassificationEvent.STATUS_UNMATCHED

                counters.queued += 1
                sample["action"] = "queue"
                if not dry_run and run is not None:
                    queue_obj, _created = UnmatchedProductQueue.objects.get_or_create(
                        product=product,
                        defaults={
                            "status": UnmatchedProductQueue.STATUS_OPEN,
                            "reason": _queue_reason(status, item),
                            "attempts": 1,
                            "last_attempt_at": dj_timezone.now(),
                        },
                    )
                    if not _created:
                        queue_obj.status = UnmatchedProductQueue.STATUS_OPEN
                        queue_obj.reason = _queue_reason(status, item)
                        queue_obj.attempts = int(queue_obj.attempts or 0) + 1
                        queue_obj.last_attempt_at = dj_timezone.now()
                        queue_obj.save(
                            update_fields=[
                                "status",
                                "reason",
                                "attempts",
                                "last_attempt_at",
                                "updated_at",
                            ]
                        )
                    ClassificationEvent.objects.create(
                        run=run,
                        product=product,
                        old_category=None,
                        new_category=None,
                        status=event_status,
                        message=_queue_reason(status, item),
                        snapshot={
                            "classification_status": status,
                            "fingerprint": (
                                resolution.fingerprint if resolution else None
                            ),
                            "features_fingerprint": item.features_fingerprint,
                        },
                    )
                if len(report.item_samples) < 50:
                    report.item_samples.append(sample)
                continue

            # --- Assignable ---
            if status not in ASSIGNABLE or resolution is None or not resolution.category_id:
                counters.error += 1
                sample["action"] = "error"
                if len(report.item_samples) < 50:
                    report.item_samples.append(sample)
                continue

            target = category_ids.get(resolution.category_id)
            if target is None:
                counters.missing_category += 1
                counters.error += 1
                sample["action"] = "missing_category"
                if len(report.item_samples) < 50:
                    report.item_samples.append(sample)
                continue

            existing = existing_assignments.get(item.product_id)
            old_category = (
                existing.storefront_category if existing is not None else None
            )
            is_override = status in {
                ResolutionStatus.OVERRIDE.value,
                ResolutionStatus.OVERRIDE_FALLBACK.value,
            }

            # Защита ручных назначений (SOURCE_MANUAL) от автоправил.
            if (
                existing is not None
                and existing.source == ProductStorefrontAssignment.SOURCE_MANUAL
                and not is_override
            ):
                counters.skipped += 1
                counters.protected_manual += 1
                sample["action"] = "skipped_protected_manual"
                if not dry_run and run is not None:
                    ClassificationEvent.objects.create(
                        run=run,
                        product=product,
                        old_category=old_category,
                        new_category=old_category,
                        status=ClassificationEvent.STATUS_SKIPPED,
                        message="protected_manual_assignment",
                        snapshot={"classification_status": status},
                    )
                if len(report.item_samples) < 50:
                    report.item_samples.append(sample)
                continue

            rule_obj = None
            if resolution.winning_rule_id:
                rule_obj = rules_by_id.get(resolution.winning_rule_id)

            source = _assignment_source(status, resolution.source.value)
            fingerprint = resolution.fingerprint
            confidence = None
            if status == ResolutionStatus.MATCH.value:
                confidence = Decimal("1.0000")

            created = False
            updated = False

            if existing is None:
                created = True
                counters.assigned += 1
                sample["action"] = "assigned"
                if not dry_run:
                    assignment = ProductStorefrontAssignment.objects.create(
                        product=product,
                        storefront_category=target,
                        source=source,
                        rule=rule_obj,
                        confidence=confidence,
                        fingerprint=fingerprint,
                        classified_at=dj_timezone.now(),
                    )
                    existing_assignments[item.product_id] = assignment
            else:
                same = (
                    existing.storefront_category_id == target.id
                    and existing.source == source
                    and (existing.rule_id == (rule_obj.id if rule_obj else None))
                    and (existing.fingerprint or None) == (fingerprint or None)
                )
                if same:
                    counters.skipped += 1
                    sample["action"] = "skipped_unchanged"
                else:
                    updated = True
                    counters.updated += 1
                    sample["action"] = "updated"
                    if not dry_run:
                        existing.storefront_category = target
                        existing.source = source
                        existing.rule = rule_obj
                        existing.confidence = confidence
                        existing.fingerprint = fingerprint
                        existing.classified_at = dj_timezone.now()
                        existing.save(
                            update_fields=[
                                "storefront_category",
                                "source",
                                "rule",
                                "confidence",
                                "fingerprint",
                                "classified_at",
                                "updated_at",
                            ]
                        )

            if not dry_run and run is not None:
                UnmatchedProductQueue.objects.filter(product=product).exclude(
                    status=UnmatchedProductQueue.STATUS_RESOLVED
                ).update(
                    status=UnmatchedProductQueue.STATUS_RESOLVED,
                    reason="resolved_by_apply",
                    updated_at=dj_timezone.now(),
                )
                ClassificationEvent.objects.create(
                    run=run,
                    product=product,
                    old_category=old_category,
                    new_category=target,
                    status=_event_status_for_write(created=created, updated=updated),
                    message=sample["action"],
                    snapshot={
                        "classification_status": status,
                        "fingerprint": fingerprint,
                        "winning_rule_code": resolution.winning_rule_code,
                        "source": source,
                    },
                )

            if len(report.item_samples) < 50:
                report.item_samples.append(sample)

        if force_rollback:
            raise ApplyClassificationError("forced_rollback_for_test")

        if not dry_run and run is not None:
            run.status = ClassificationRun.STATUS_COMPLETED
            run.finished_at = dj_timezone.now()
            run.stats = report.to_dict()["summary"]
            run.save(update_fields=["status", "finished_at", "stats"])
        return run

    if dry_run:
        _process()
        return report

    try:
        with transaction.atomic():
            _process()
    except ApplyClassificationError:
        if force_rollback:
            report.notes.append("transaction rolled back (forced)")
            report.run_id = None
            # Counters reflect attempted work before rollback; zero writes remain.
            return report
        raise

    return report


def format_apply_summary(report: ApplyReport | dict[str, Any]) -> str:
    data = report.to_dict() if isinstance(report, ApplyReport) else report
    s = data["summary"]
    mode = "DRY-RUN" if data.get("dry_run") else "APPLY"
    lines = [
        f"Storefront apply ({mode})",
        f"  run_id: {data.get('run_id')}",
        f"  assigned: {s['assigned']}",
        f"  updated: {s['updated']}",
        f"  skipped: {s['skipped']} (protected_manual={s['protected_manual']})",
        f"  conflict: {s['conflict']}",
        f"  needs_review: {s['needs_review']}",
        f"  unmatched: {s['unmatched']}",
        f"  error: {s['error']}",
        f"  queued: {s['queued']}",
    ]
    return "\n".join(lines)
