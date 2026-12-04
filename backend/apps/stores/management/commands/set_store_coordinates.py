"""
Применить проверенные адрес/координаты магазинов по slug.

Меняет только name/address/city/latitude/longitude.
Slug, график, остатки, 1С-поля не трогает.

По умолчанию dry-run. Запись — только с --apply.

Примеры:
  python manage.py set_store_coordinates
  python manage.py set_store_coordinates --apply
  python manage.py set_store_coordinates --apply --force
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.stores.models import Store

DEFAULT_DATA = (
    Path(__file__).resolve().parents[2] / "data" / "store_coordinates_yandex_verified.json"
)


def load_payload(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CommandError(f"Cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CommandError(f"Invalid JSON in {path}: {exc}") from exc


def parse_coord(raw) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        raise CommandError(f"Invalid coordinate value: {raw!r}") from exc


class Command(BaseCommand):
    help = (
        "Sync Store name/address/city/coordinates from verified JSON by slug. "
        "Default: dry-run."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            type=str,
            default=str(DEFAULT_DATA),
            help="Path to verified coordinates JSON.",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist changes (without this flag only prints the plan).",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Overwrite latitude/longitude even if already set to different values.",
        )

    def handle(self, *args, **options):
        path = Path(options["file"])
        if not path.is_file():
            raise CommandError(f"File not found: {path}")

        payload = load_payload(path)
        rows = payload.get("stores") or []
        if not isinstance(rows, list) or not rows:
            raise CommandError("JSON must contain non-empty 'stores' list")

        apply = bool(options["apply"])
        force = bool(options["force"])
        planned = skipped = updated = missing = 0

        for row in rows:
            slug = (row.get("slug") or "").strip()
            if not slug:
                raise CommandError("Each store entry must have slug")

            store = Store.objects.filter(slug=slug).first()
            if store is None:
                self.stdout.write(self.style.ERROR(f"MISSING store slug={slug}"))
                missing += 1
                continue

            desired_name = (row.get("name") or "").strip() or None
            desired_address = (row.get("address") or row.get("db_address") or "").strip() or None
            desired_city = (row.get("city") or row.get("db_city") or "").strip() or None
            lat = parse_coord(row.get("latitude"))
            lon = parse_coord(row.get("longitude"))
            status = row.get("status") or ""

            changes: dict[str, object] = {}
            plan_bits: list[str] = []

            if desired_name and store.name != desired_name:
                changes["name"] = desired_name
                plan_bits.append(f"name {store.name!r} -> {desired_name!r}")
            if desired_address and store.address != desired_address:
                changes["address"] = desired_address
                plan_bits.append(f"address {store.address!r} -> {desired_address!r}")
            if desired_city and store.city != desired_city:
                changes["city"] = desired_city
                plan_bits.append(f"city {store.city!r} -> {desired_city!r}")

            if lat is None or lon is None:
                if status:
                    self.stdout.write(
                        self.style.WARNING(
                            f"NOTE {slug}: no coordinates ({status}); address fields may still update"
                        )
                    )
                # Явный null в verified JSON: снимаем устаревшие координаты
                # (например Коста 201 → 199 без подтверждённой точки).
                clear_statuses = {
                    "pending_verified_coords",
                    "skipped_no_physical_address",
                }
                if status in clear_statuses and (
                    store.latitude is not None or store.longitude is not None
                ):
                    changes["latitude"] = None
                    changes["longitude"] = None
                    plan_bits.append(
                        f"coords ({store.latitude}, {store.longitude}) -> (None, None)"
                    )
            else:
                coords_differ = store.latitude != lat or store.longitude != lon
                has_existing = store.latitude is not None and store.longitude is not None
                if coords_differ and has_existing and not force:
                    self.stdout.write(
                        self.style.WARNING(
                            f"SKIP coords {slug}: already has "
                            f"({store.latitude}, {store.longitude}); use --force to overwrite"
                        )
                    )
                elif coords_differ:
                    changes["latitude"] = lat
                    changes["longitude"] = lon
                    plan_bits.append(
                        f"coords ({store.latitude}, {store.longitude}) -> ({lat}, {lon})"
                    )

            if not changes:
                self.stdout.write(f"OK {slug}: already up to date")
                skipped += 1
                continue

            planned += 1
            mode = "APPLY" if apply else "PLAN"
            self.stdout.write(f"{mode} {slug}: " + "; ".join(plan_bits))
            if apply:
                for field, value in changes.items():
                    setattr(store, field, value)
                update_fields = list(changes.keys()) + ["updated_at"]
                store.save(update_fields=update_fields)
                updated += 1

        self.stdout.write(
            f"Done. planned={planned} updated={updated} skipped={skipped} missing={missing} "
            f"mode={'apply' if apply else 'dry-run'}"
        )
        if missing:
            raise CommandError(f"{missing} store slug(s) not found")
