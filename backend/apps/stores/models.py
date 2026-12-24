"""
Модели магазинов и наличия: Store, Stock (задачи 1.3.1, 1.3.2).
Атомарное резервирование (reserve_atomic) для защиты от гонок при создании заказов.
"""

import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F
from django.utils import timezone

from .utils import generate_unique_manager_slug, generate_unique_store_slug
from .working_hours import daily_working_hours

# Серия (onec_series_id) — одна физическая единица товара на складе.
SERIES_MAX_QUANTITY = 1


def _invalidate_catalog_availability(reason: str) -> None:
    """QuerySet.update резерва не вызывает сигналы Stock — наличие в каталоге инвалидируется явно."""
    from apps.products.cache_utils import SCOPE_PRODUCTS, invalidate_catalog

    invalidate_catalog({SCOPE_PRODUCTS}, reason=reason)


def store_image_upload_to(instance, filename):
    return f"stores/{timezone.now():%Y/%m}/{filename}"


def manager_photo_upload_to(instance, filename):
    """ASCII-only filename: кириллица в имени давала %D0… и double-encode 404 на сайте."""
    import os

    _root, ext = os.path.splitext(filename or "")
    ext = (ext or ".jpg").lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        ext = ".jpg"
    return f"managers/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{ext}"


class Store(models.Model):
    """Магазин."""

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    name = models.CharField(max_length=255, verbose_name="Название")
    slug = models.SlugField(max_length=255, unique=True, verbose_name="Slug")
    onec_warehouse_id = models.CharField(
        max_length=64,
        unique=True,
        blank=True,
        null=True,
        db_index=True,
        verbose_name="ID склада в 1С",
        help_text="Внешний идентификатор склада (Товар.skladID).",
    )
    onec_warehouse_name = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name="Название склада в 1С",
        help_text="Как в выгрузке (Товар.sklad), например Apple Room.",
    )
    is_warehouse = models.BooleanField(
        default=False,
        verbose_name="Внутренний склад",
        help_text=(
            "True для внутреннего склада (например tech-sklad): скрыт из публичного списка "
            "магазинов, карты и самовывоза; остатки и 1С продолжают учитывать точку."
        ),
    )
    address = models.CharField(max_length=500, verbose_name="Адрес")
    city = models.CharField(max_length=255, verbose_name="Город")
    phone = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name="Телефон",
    )
    email = models.EmailField(
        blank=True,
        null=True,
        verbose_name="Email",
    )
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        verbose_name="Широта",
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        verbose_name="Долгота",
    )
    working_hours = models.JSONField(
        default=dict,
        blank=True,
        verbose_name="Часы работы",
        help_text='Например: {"monday": "10:00-20:00", ...}. Ежедневно или по дням.',
    )
    description = models.TextField(blank=True, verbose_name="Описание")
    meta_title = models.CharField(max_length=255, blank=True, verbose_name="Meta title")
    meta_description = models.CharField(max_length=500, blank=True, verbose_name="Meta description")
    is_active = models.BooleanField(default=True, verbose_name="Активен")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Дата обновления")

    class Meta:
        db_table = "stores_store"
        verbose_name = "Магазин"
        verbose_name_plural = "Магазины"
        ordering = ["city", "name"]
        indexes = [
            models.Index(fields=["slug"]),
            models.Index(fields=["is_active"]),
            models.Index(fields=["city"]),
        ]

    def __str__(self):
        return f"{self.name} ({self.city})"

    def save(self, *args, **kwargs):
        # Авто-slug только если пустой — существующие адреса не переписываем.
        if not (self.slug or "").strip():
            self.slug = generate_unique_store_slug(self.name, exclude_pk=self.pk)
        if not self.working_hours:
            self.working_hours = daily_working_hours()
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return f"/stores/{self.slug}/"


class StoreImage(models.Model):
    """Изображение для страницы магазина (галерея, баннеры)."""

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="images",
        verbose_name="Магазин",
    )
    image = models.ImageField(upload_to=store_image_upload_to, verbose_name="Изображение")
    alt_text = models.CharField(max_length=255, blank=True, verbose_name="Alt-текст")
    sort_order = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    is_active = models.BooleanField(default=True, verbose_name="Активно")

    class Meta:
        db_table = "stores_storeimage"
        verbose_name = "Изображение магазина"
        verbose_name_plural = "Изображения магазинов"
        ordering = ["sort_order", "id"]

    def __str__(self):
        return f"{self.store.name} — image {self.pk}"


class Manager(models.Model):
    """Менеджер магазина (для привязки оценки к конкретному человеку)."""

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    name = models.CharField(max_length=255, verbose_name="ФИО")
    # allow_unicode=True: существующие публичные /staff/<slug>/ сгенерированы через
    # slugify(..., allow_unicode=True) и содержат кириллицу.
    slug = models.SlugField(
        max_length=255,
        unique=True,
        allow_unicode=True,
        verbose_name="Slug",
    )
    job_title = models.CharField(max_length=255, blank=True, verbose_name="Должность")
    bio = models.TextField(blank=True, verbose_name="О себе")
    photo = models.ImageField(
        upload_to=manager_photo_upload_to,
        blank=True,
        null=True,
        verbose_name="Фото",
    )
    photo_2 = models.ImageField(
        upload_to=manager_photo_upload_to,
        blank=True,
        null=True,
        verbose_name="Фото 2",
    )
    photo_alt = models.CharField(max_length=255, blank=True, verbose_name="Alt фото 1")
    photo_2_alt = models.CharField(max_length=255, blank=True, verbose_name="Alt фото 2")
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="managers",
        verbose_name="Магазин",
    )
    is_active = models.BooleanField(default=True, verbose_name="Активен")
    order = models.PositiveSmallIntegerField(
        default=0,
        verbose_name="Порядок вывода",
    )

    class Meta:
        db_table = "stores_manager"
        verbose_name = "Менеджер"
        verbose_name_plural = "Менеджеры"
        ordering = ["store", "order", "name"]

    def __str__(self):
        return f"{self.name} — {self.store.name}"

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = generate_unique_manager_slug(self.name, exclude_pk=self.pk)
        super().save(*args, **kwargs)


class Stock(models.Model):
    """Наличие товара в магазине."""

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    product = models.ForeignKey(
        "products.Product",
        # ONEC-023: CASCADE терял остатки/резервы при удалении Product.
        # PROTECT + архивация (is_active=False) сохраняют складскую целостность.
        on_delete=models.PROTECT,
        related_name="stock_items",
        verbose_name="Товар",
    )
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="stock_items",
        verbose_name="Магазин",
    )
    onec_series_id = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_index=True,
        verbose_name="seriesId 1С",
        help_text="UUID серии; пустая строка — товар без серии на этом складе",
    )
    onec_series_name = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name="Название серии 1С",
    )
    quantity = models.PositiveIntegerField(
        default=0,
        verbose_name="Количество",
    )
    reserved_quantity = models.PositiveIntegerField(
        default=0,
        verbose_name="Зарезервировано",
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Дата обновления")

    class Meta:
        db_table = "stores_stock"
        verbose_name = "Остаток"
        verbose_name_plural = "Остатки"
        constraints = [
            models.UniqueConstraint(
                fields=["product", "store", "onec_series_id"],
                name="stores_stock_product_store_series_uniq",
            ),
        ]
        indexes = [
            # Имена из 0001/0006 — иначе makemigrations предлагает RenameIndex.
            models.Index(fields=["product"], name="stores_stoc_product_94053f_idx"),
            models.Index(fields=["store"], name="stores_stoc_store_i_36a02e_idx"),
            models.Index(fields=["onec_series_id"], name="stores_stoc_onec_se_4b8e1a_idx"),
        ]

    def __str__(self):
        return f"{self.product} — {self.store}: {self.available_quantity}"

    def clean(self):
        super().clean()
        if (self.onec_series_id or "").strip() and int(self.quantity or 0) > SERIES_MAX_QUANTITY:
            raise ValidationError(
                {"quantity": f"Серия — одна единица: количество не может быть больше {SERIES_MAX_QUANTITY}."}
            )

    @property
    def available_quantity(self):
        """Доступно: quantity - reserved_quantity."""
        return max(0, self.quantity - self.reserved_quantity)

    def reserve(self, amount):
        """Резервирование количества. Не проверяет доступность — вызывающий должен проверить.
        Для создания заказов используйте reserve_atomic() внутри transaction.atomic()."""
        if amount <= 0:
            return
        self.reserved_quantity += amount
        self.save(update_fields=["reserved_quantity", "updated_at"])

    @classmethod
    def available_from_stock_rows(cls, rows) -> int:
        """Сумма available по уже загруженным строкам Stock (prefetch-friendly)."""
        total = 0
        for row in rows:
            total += max(0, int(row.quantity) - int(row.reserved_quantity))
        return total

    @classmethod
    def available_quantity_at_store(cls, product_id, store_id) -> int:
        """Суммарный доступный остаток товара в конкретном магазине (все серии)."""
        from apps.stores.stock_ops import sum_available_quantity

        return sum_available_quantity(cls.objects.filter(product_id=product_id, store_id=store_id))

    @classmethod
    def available_quantity_retail(cls, product_id, store_id=None) -> int:
        """
        Доступный остаток для покупателя по активным точкам (включая is_warehouse /
        Apple Room — метка «склад», но участие в наличии то же, что у магазина).
        Суммирует все серии product+store. Одна SQL-агрегация (BLOCK 6).
        """
        from apps.stores.stock_ops import sum_available_quantity

        qs = cls.objects.filter(
            product_id=product_id,
            store__is_active=True,
        )
        if store_id is not None:
            qs = qs.filter(store_id=store_id)
        return sum_available_quantity(qs)

    @classmethod
    def public_stock_rows_from_prefetched(cls, rows, *, product_id) -> list[dict]:
        """Агрегация серий по розничным магазинам из prefetch (ONEC-010, без доп. SQL)."""
        buckets: dict[str, dict] = {}
        order: list[str] = []
        for row in rows:
            store = getattr(row, "store", None)
            if store is not None and not getattr(store, "is_active", True):
                continue
            if store is not None and getattr(store, "is_warehouse", False):
                continue
            sid = str(row.store_id)
            if sid not in buckets:
                buckets[sid] = {
                    "product": str(product_id),
                    "store": sid,
                    "quantity": 0,
                    "available_quantity": 0,
                    "_city": getattr(store, "city", "") if store else "",
                    "_name": getattr(store, "name", "") if store else "",
                }
                order.append(sid)
            buckets[sid]["quantity"] += int(row.quantity)
            buckets[sid]["available_quantity"] += max(0, int(row.quantity) - int(row.reserved_quantity))
        order.sort(key=lambda sid: (buckets[sid]["_city"], buckets[sid]["_name"], sid))
        out = []
        for sid in order:
            row = buckets[sid]
            # Покупателю только магазины с положительным доступным остатком
            # (quantity - reserved); ноль / только резерв / отрицательный — скрываем.
            if int(row["available_quantity"]) <= 0:
                continue
            out.append(
                {
                    "product": row["product"],
                    "store": row["store"],
                    "quantity": row["quantity"],
                    "available_quantity": row["available_quantity"],
                }
            )
        return out

    @classmethod
    def aggregated_public_stock_for_product(cls, product_id) -> list[dict]:
        """
        ONEC-010: одна строка на активный розничный магазин с суммой quantity /
        available по всем сериям. Порядок: city, name.
        Внутренний склад (is_warehouse) скрыт из построчного наличия;
        его остаток учитывается отдельно через available_quantity_retail.
        Только магазины с available_quantity > 0.
        """
        qs = (
            cls.objects.filter(
                product_id=product_id,
                store__is_active=True,
                store__is_warehouse=False,
            )
            .select_related("store")
            .order_by("store__city", "store__name", "onec_series_id", "pk")
        )
        buckets: dict[str, dict] = {}
        order: list[str] = []
        for row in qs:
            sid = str(row.store_id)
            if sid not in buckets:
                buckets[sid] = {
                    "product": str(row.product_id),
                    "store": sid,
                    "quantity": 0,
                    "available_quantity": 0,
                }
                order.append(sid)
            buckets[sid]["quantity"] += int(row.quantity)
            buckets[sid]["available_quantity"] += max(0, int(row.quantity) - int(row.reserved_quantity))
        return [
            buckets[sid]
            for sid in order
            if int(buckets[sid]["available_quantity"]) > 0
        ]

    @classmethod
    def aggregated_public_stock_for_store(cls, store_id) -> list[dict]:
        """
        Публичные остатки магазина: одна строка на активный товар,
        сумма по сериям (без reserved / seriesId). «Склад» не исключается.
        """
        qs = (
            cls.objects.filter(
                store_id=store_id,
                store__is_active=True,
                product__is_active=True,
            )
            .select_related("product", "store")
            .order_by("product__title", "onec_series_id", "pk")
        )
        buckets: dict[str, dict] = {}
        order: list[str] = []
        for row in qs:
            pid = str(row.product_id)
            if pid not in buckets:
                buckets[pid] = {
                    "product": pid,
                    "store": str(row.store_id),
                    "quantity": 0,
                    "available_quantity": 0,
                }
                order.append(pid)
            buckets[pid]["quantity"] += int(row.quantity)
            buckets[pid]["available_quantity"] += max(0, int(row.quantity) - int(row.reserved_quantity))
        return [
            buckets[pid]
            for pid in order
            if int(buckets[pid]["available_quantity"]) > 0
        ]

    @classmethod
    def reserve_series_atomic(cls, product_id, store_id, series_id, amount=1):
        """
        Атомарно зарезервировать конкретную серию в магазине.
        Не переносит резерв на другой магазин и не подменяет seriesId.
        """
        if amount <= 0:
            return True
        series_id = (series_id or "").strip()
        if not series_id:
            return False
        updated = cls.objects.filter(
            product_id=product_id,
            store_id=store_id,
            onec_series_id=series_id,
            quantity__gte=F("reserved_quantity") + int(amount),
        ).update(
            reserved_quantity=F("reserved_quantity") + int(amount),
            updated_at=timezone.now(),
        )
        if updated:
            _invalidate_catalog_availability("stock_reserve_series")
        return updated == 1

    @classmethod
    def release_series_atomic(cls, product_id, store_id, series_id, amount=1):
        """Снять резерв конкретной серии в магазине."""
        if amount <= 0:
            return True
        series_id = (series_id or "").strip()
        if not series_id:
            return False
        take = int(amount)
        updated = cls.objects.filter(
            product_id=product_id,
            store_id=store_id,
            onec_series_id=series_id,
            reserved_quantity__gte=take,
        ).update(
            reserved_quantity=F("reserved_quantity") - take,
            updated_at=timezone.now(),
        )
        if updated:
            _invalidate_catalog_availability("stock_release_series")
        return updated == 1

    @classmethod
    def reserve_atomic(cls, product_id, store_id, amount):
        """
        Атомарно зарезервировать количество в выбранном магазине.
        Серийные строки (onec_series_id ≠ '') не используются — для них
        reserve_series_atomic. Берутся только строки без серии.
        """
        if amount <= 0:
            return True
        need = int(amount)
        rows = list(
            cls.objects.select_for_update()
            .filter(product_id=product_id, store_id=store_id, onec_series_id="")
            .order_by("pk")
        )
        plan = []
        remaining = need
        for row in rows:
            if remaining <= 0:
                break
            available = int(row.quantity) - int(row.reserved_quantity)
            if available <= 0:
                continue
            take = min(available, remaining)
            plan.append((row.pk, take))
            remaining -= take
        if remaining > 0:
            return False
        applied = 0
        for pk, take in plan:
            updated = cls.objects.filter(
                pk=pk,
                quantity__gte=F("reserved_quantity") + take,
            ).update(
                reserved_quantity=F("reserved_quantity") + take,
                updated_at=timezone.now(),
            )
            if updated != 1:
                break
            applied += 1
        if applied:
            _invalidate_catalog_availability("stock_reserve")
        return applied == len(plan)

    @classmethod
    def release_at_store(cls, product_id, store_id, amount):
        """Снять резерв несерийного остатка в конкретном магазине."""
        if amount <= 0:
            return True
        need = int(amount)
        rows = list(
            cls.objects.select_for_update()
            .filter(
                product_id=product_id,
                store_id=store_id,
                onec_series_id="",
                reserved_quantity__gt=0,
            )
            .order_by("-reserved_quantity", "pk")
        )
        remaining = need
        for row in rows:
            if remaining <= 0:
                break
            take = min(int(row.reserved_quantity), remaining)
            if take <= 0:
                continue
            updated = cls.objects.filter(
                pk=row.pk,
                reserved_quantity__gte=take,
            ).update(
                reserved_quantity=F("reserved_quantity") - take,
                updated_at=timezone.now(),
            )
            if updated == 1:
                remaining -= take
        if remaining < need:
            _invalidate_catalog_availability("stock_release_at_store")
        return remaining == 0

    @classmethod
    def reserve_for_delivery(cls, product_id, amount):
        """
        Зарезервировать quantity для доставки по сети магазинов (жадно по складам).
        Все строки Stock по товару блокируются через select_for_update; при нехватке
        суммарного остатка резерв **не** создаётся (без частичного успеха).
        Только внутри transaction.atomic().
        """
        if amount <= 0:
            return True
        need = int(amount)
        rows = list(cls.objects.select_for_update().filter(product_id=product_id).order_by("store_id", "pk"))
        plan = []
        remaining = need
        for row in rows:
            if remaining <= 0:
                break
            available = int(row.quantity) - int(row.reserved_quantity)
            if available <= 0:
                continue
            take = min(available, remaining)
            plan.append((row.pk, take))
            remaining -= take
        if remaining > 0:
            return False
        applied = 0
        for pk, take in plan:
            updated = cls.objects.filter(
                pk=pk,
                quantity__gte=F("reserved_quantity") + take,
            ).update(
                reserved_quantity=F("reserved_quantity") + take,
                updated_at=timezone.now(),
            )
            if updated != 1:
                break
            applied += 1
        if applied:
            _invalidate_catalog_availability("stock_reserve_for_delivery")
        return applied == len(plan)

    def release(self, amount):
        """Освобождение резерва."""
        if amount <= 0:
            return
        self.reserved_quantity = max(0, self.reserved_quantity - amount)
        self.save(update_fields=["reserved_quantity", "updated_at"])

    @classmethod
    def release_for_delivery(cls, product_id, amount):
        """
        Снять резерв по товару в сети (зеркало reserve_for_delivery).
        Жадно уменьшает reserved_quantity со складов с наибольшим резервом.
        Без журнала резерваций по заказу — лучшее приближение при текущей модели.
        Только внутри transaction.atomic().
        """
        if amount <= 0:
            return True
        need = int(amount)
        rows = list(
            cls.objects.select_for_update()
            .filter(product_id=product_id, reserved_quantity__gt=0)
            .order_by("-reserved_quantity", "store_id", "pk")
        )
        remaining = need
        for row in rows:
            if remaining <= 0:
                break
            take = min(int(row.reserved_quantity), remaining)
            if take <= 0:
                continue
            updated = cls.objects.filter(
                pk=row.pk,
                reserved_quantity__gte=take,
            ).update(
                reserved_quantity=F("reserved_quantity") - take,
                updated_at=timezone.now(),
            )
            if updated == 1:
                remaining -= take
        if remaining < need:
            _invalidate_catalog_availability("stock_release_for_delivery")
        return remaining == 0


class StockMovement(models.Model):
    """
    Журнал складских операций по резерву/остатку (INT-009).
    Пишется в той же транзакции, что и изменение Stock.
    """

    OP_RESERVE = "reserve"
    OP_RELEASE = "release"
    OP_DEDUCTION = "deduction"
    OP_RESTOCK = "restock"
    OP_RECONCILIATION = "reconciliation"
    OP_CORRECTION = "correction"
    OP_CHOICES = [
        (OP_RESERVE, "Резерв"),
        (OP_RELEASE, "Снятие резерва"),
        (OP_DEDUCTION, "Списание"),
        (OP_RESTOCK, "Возврат на склад"),
        (OP_RECONCILIATION, "Сверка"),
        (OP_CORRECTION, "Корректировка"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_movements",
    )
    store = models.ForeignKey(
        Store,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_movements",
    )
    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_movements",
    )
    order_item = models.ForeignKey(
        "orders.OrderItem",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_movements",
    )
    operation = models.CharField(max_length=32, choices=OP_CHOICES, db_index=True)
    quantity = models.PositiveIntegerField(default=0)
    reserved_before = models.IntegerField(default=0)
    reserved_after = models.IntegerField(default=0)
    stock_quantity_before = models.IntegerField(null=True, blank=True)
    stock_quantity_after = models.IntegerField(null=True, blank=True)
    onec_series_id = models.CharField(max_length=64, blank=True, default="")
    reason = models.CharField(max_length=255, blank=True, default="")
    source = models.CharField(max_length=64, blank=True, default="")
    idempotency_key = models.CharField(max_length=128, unique=True, db_index=True)
    success = models.BooleanField(default=True)
    error_message = models.CharField(max_length=512, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "stores_stock_movement"
        verbose_name = "Складская операция"
        verbose_name_plural = "Складские операции"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.operation} {self.quantity} ({self.idempotency_key})"
