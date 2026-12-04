"""
Админ-панель магазинов (задача 1.3.5).

ONEC-022: Stock в Django Admin — только просмотр.
Изменение quantity/reserved — через Admin API (stock_ops + StockMovement) или 1С.
"""

from django import forms
from django.contrib import admin

from .models import Manager, Stock, Store, StoreImage
from .utils import generate_unique_store_slug
from .working_hours import (
    DEFAULT_CLOSE,
    DEFAULT_OPEN,
    WEEKDAY_KEYS,
    build_working_hours,
    is_daily_schedule,
    parse_open_close,
)


class StoreImageInline(admin.TabularInline):
    model = StoreImage
    extra = 0
    fields = ("image", "alt_text", "sort_order", "is_active")
    show_change_link = False


class ManagerInline(admin.TabularInline):
    model = Manager
    extra = 0
    fields = ("name", "slug", "job_title", "order", "is_active")
    readonly_fields = ("slug",)
    prepopulated_fields = {}


class StockInline(admin.TabularInline):
    """Только просмотр остатков на карточке магазина (ONEC-022)."""

    model = Stock
    extra = 0
    can_delete = False
    fields = (
        "product",
        "onec_series_id",
        "onec_series_name",
        "quantity",
        "reserved_quantity",
        "updated_at",
    )
    readonly_fields = fields
    raw_id_fields = ("product",)

    def has_add_permission(self, request, obj=None):
        return False


class StoreAdminForm(forms.ModelForm):
    """Удобный редактор графика: ежедневно или по дням недели."""

    schedule_daily = forms.BooleanField(
        required=False,
        initial=True,
        label="Ежедневно",
        help_text="Одинаковое время открытия и закрытия все дни недели.",
    )
    open_time = forms.TimeField(
        required=False,
        label="Время открытия",
        widget=forms.TimeInput(attrs={"type": "time", "step": 60}),
        input_formats=["%H:%M", "%H:%M:%S"],
    )
    close_time = forms.TimeField(
        required=False,
        label="Время закрытия",
        widget=forms.TimeInput(attrs={"type": "time", "step": 60}),
        input_formats=["%H:%M", "%H:%M:%S"],
    )

    class Meta:
        model = Store
        fields = "__all__"
        widgets = {
            "working_hours": forms.HiddenInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Динамические поля по дням (для индивидуального графика).
        for day in WEEKDAY_KEYS:
            self.fields[f"{day}_open"] = forms.TimeField(
                required=False,
                label=f"{day} открытие",
                widget=forms.TimeInput(attrs={"type": "time", "step": 60}),
                input_formats=["%H:%M", "%H:%M:%S"],
            )
            self.fields[f"{day}_close"] = forms.TimeField(
                required=False,
                label=f"{day} закрытие",
                widget=forms.TimeInput(attrs={"type": "time", "step": 60}),
                input_formats=["%H:%M", "%H:%M:%S"],
            )
            self.fields[f"{day}_enabled"] = forms.BooleanField(
                required=False,
                label=f"{day} работает",
                initial=True,
            )

        wh = {}
        if self.instance and self.instance.pk:
            wh = self.instance.working_hours or {}
        daily = is_daily_schedule(wh) if wh else True
        self.fields["schedule_daily"].initial = daily
        open_s, close_s = parse_open_close(wh)
        self.fields["open_time"].initial = open_s
        self.fields["close_time"].initial = close_s

        for day in WEEKDAY_KEYS:
            raw = str((wh or {}).get(day) or "").strip()
            if raw:
                o, c = parse_open_close({day: raw})
                self.fields[f"{day}_open"].initial = o
                self.fields[f"{day}_close"].initial = c
                self.fields[f"{day}_enabled"].initial = True
            else:
                self.fields[f"{day}_open"].initial = open_s
                self.fields[f"{day}_close"].initial = close_s
                self.fields[f"{day}_enabled"].initial = bool(wh) and day in wh

        # Slug: при создании можно оставить пустым — сгенерируется из названия.
        if "slug" in self.fields:
            self.fields["slug"].required = False
            self.fields["slug"].help_text = (
                "Оставьте пустым при создании — сформируется из названия. "
                "У существующего магазина не меняйте без необходимости (ссылки)."
            )

    def clean(self):
        cleaned = super().clean()
        daily = bool(cleaned.get("schedule_daily"))
        open_t = cleaned.get("open_time")
        close_t = cleaned.get("close_time")
        open_s = open_t.strftime("%H:%M") if open_t else DEFAULT_OPEN
        close_s = close_t.strftime("%H:%M") if close_t else DEFAULT_CLOSE

        if daily:
            cleaned["working_hours"] = build_working_hours(
                daily=True, open_time=open_s, close_time=close_s
            )
        else:
            per_day = {}
            for day in WEEKDAY_KEYS:
                if not cleaned.get(f"{day}_enabled"):
                    continue
                o = cleaned.get(f"{day}_open")
                c = cleaned.get(f"{day}_close")
                per_day[day] = {
                    "open": o.strftime("%H:%M") if o else open_s,
                    "close": c.strftime("%H:%M") if c else close_s,
                }
            cleaned["working_hours"] = build_working_hours(
                daily=False,
                open_time=open_s,
                close_time=close_s,
                per_day=per_day,
            )

        slug = (cleaned.get("slug") or "").strip()
        name = (cleaned.get("name") or "").strip()
        if not slug:
            if self.instance and self.instance.pk and self.instance.slug:
                cleaned["slug"] = self.instance.slug
            else:
                cleaned["slug"] = generate_unique_store_slug(
                    name, exclude_pk=self.instance.pk if self.instance else None
                )
        return cleaned


@admin.register(Store)
class StoreAdmin(admin.ModelAdmin):
    form = StoreAdminForm
    list_display = (
        "name",
        "slug",
        "city",
        "address",
        "is_active",
        "is_warehouse",
        "onec_warehouse_id",
        "created_at",
    )
    search_fields = ("name", "slug", "city", "address", "onec_warehouse_id", "onec_warehouse_name")
    list_filter = ("is_active", "is_warehouse", "city")
    readonly_fields = ("id", "created_at", "updated_at")

    def get_readonly_fields(self, request, obj=None):
        # Существующий магазин: slug только для просмотра (URL не ломаем).
        ro = list(super().get_readonly_fields(request, obj))
        if obj is not None:
            if "slug" not in ro:
                ro.append("slug")
        return ro

    fieldsets = (
        (
            None,
            {
                "fields": (
                    "id",
                    "name",
                    "slug",
                    "city",
                    "address",
                    "phone",
                    "email",
                    "latitude",
                    "longitude",
                    "description",
                    "is_active",
                )
            },
        ),
        (
            "График работы",
            {
                "fields": (
                    "schedule_daily",
                    "open_time",
                    "close_time",
                    "monday_enabled",
                    "monday_open",
                    "monday_close",
                    "tuesday_enabled",
                    "tuesday_open",
                    "tuesday_close",
                    "wednesday_enabled",
                    "wednesday_open",
                    "wednesday_close",
                    "thursday_enabled",
                    "thursday_open",
                    "thursday_close",
                    "friday_enabled",
                    "friday_open",
                    "friday_close",
                    "saturday_enabled",
                    "saturday_open",
                    "saturday_close",
                    "sunday_enabled",
                    "sunday_open",
                    "sunday_close",
                    "working_hours",
                ),
                "description": (
                    "Отметьте «Ежедневно» для одного интервала на всю неделю. "
                    "Снимите галочку — настройте дни по отдельности."
                ),
            },
        ),
        (
            "1С / склад",
            {
                "fields": (
                    "onec_warehouse_id",
                    "onec_warehouse_name",
                    "is_warehouse",
                ),
                "description": (
                    "onec_warehouse_id обязателен для синхронизации заказов. "
                    "is_warehouse=True — внутренний склад: скрыт из публичного списка/карты/"
                    "самовывоза, но остатки и 1С продолжают учитывать точку."
                ),
            },
        ),
        (
            "SEO",
            {"fields": ("meta_title", "meta_description")},
        ),
        (
            "Служебное",
            {"fields": ("created_at", "updated_at")},
        ),
    )
    inlines = [StoreImageInline, ManagerInline, StockInline]

    class Media:
        js = ("admin/js/store_schedule.js",)


@admin.register(Manager)
class ManagerAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "store", "job_title", "order", "is_active")
    list_filter = ("is_active", "store")
    search_fields = ("name", "slug", "store__name")
    readonly_fields = ("slug",)
    raw_id_fields = ("store",)
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "store",
                    "name",
                    "slug",
                    "job_title",
                    "bio",
                    "order",
                    "is_active",
                )
            },
        ),
        (
            "Фото",
            {
                "fields": (
                    ("photo", "photo_alt"),
                    ("photo_2", "photo_2_alt"),
                )
            },
        ),
    )


@admin.register(Stock)
class StockAdmin(admin.ModelAdmin):
    """
    ONEC-022: остатки только для просмотра.
    Ручная правка quantity — Admin API → apply_quantity_correction (с StockMovement).
    reserved_quantity — только через сервисы заказов (reserve/release).
    """

    list_display = (
        "product",
        "store",
        "onec_series_id",
        "quantity",
        "reserved_quantity",
        "available_quantity_display",
        "updated_at",
    )
    list_filter = ("store",)
    search_fields = ("product__title", "store__name", "onec_series_id")
    readonly_fields = (
        "id",
        "product",
        "store",
        "onec_series_id",
        "onec_series_name",
        "quantity",
        "reserved_quantity",
        "available_quantity_display",
        "updated_at",
    )
    fields = readonly_fields

    @admin.display(description="Доступно")
    def available_quantity_display(self, obj):
        return obj.available_quantity

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        # Не удаляем складские записи из Admin: история / резервы / sync 1С.
        return False

    def save_model(self, request, obj, form, change):
        # Readonly UI + no-op на случай обхода формы.
        return
