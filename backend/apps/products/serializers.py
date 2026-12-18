"""
Сериализаторы каталога (задача 1.2.5).
"""

from rest_framework import serializers

from config.public_urls import absolute_media_url

from .models import Category, Product, ProductColor, ProductImage, ProductSpec
from .pricing import cash_price, non_cash_price


class CategorySerializer(serializers.ModelSerializer):
    """
    Категория 1С: иерархия через parent, без параллельной витринной таксономии.

    children_count / products_count — из annotate queryset; иначе 0.
    """

    children_count = serializers.SerializerMethodField()
    products_count = serializers.SerializerMethodField()

    class Meta:
        model = Category
        fields = (
            "id",
            "title",
            "slug",
            "parent",
            "image",
            "description",
            "meta_title",
            "meta_description",
            "onec_code",
            "sort_order",
            "is_catalog_main",
            "catalog_main_sort",
            "children_count",
            "products_count",
        )
        read_only_fields = fields

    def get_children_count(self, obj) -> int:
        return int(getattr(obj, "children_count", 0) or 0)

    def get_products_count(self, obj) -> int:
        return int(getattr(obj, "products_count", 0) or 0)


class ProductColorSerializer(serializers.ModelSerializer):
    """Вариант цвета для PDP и фильтрации галереи."""

    cash_price = serializers.SerializerMethodField()
    non_cash_price = serializers.SerializerMethodField()

    class Meta:
        model = ProductColor
        fields = (
            "id",
            "slug",
            "label",
            "hex",
            "sort_order",
            "is_active",
            "price",
            "old_price",
            "cash_price",
            "non_cash_price",
        )
        read_only_fields = fields

    def get_cash_price(self, obj) -> str:
        return str(cash_price(obj.effective_price(), is_serial=bool(obj.product.is_serial)))

    def get_non_cash_price(self, obj) -> str:
        return str(non_cash_price(obj.effective_price(), is_serial=bool(obj.product.is_serial)))


class ProductImageSerializer(serializers.ModelSerializer):
    """Изображение товара: id, image (абсолютный URL), is_main, alt_text, color, sort_order."""

    image = serializers.SerializerMethodField()
    color = ProductColorSerializer(read_only=True)

    class Meta:
        model = ProductImage
        fields = ("id", "image", "is_main", "alt_text", "color", "sort_order")
        read_only_fields = fields

    def get_image(self, obj):
        if not obj.image:
            return None
        request = self.context.get("request")
        return absolute_media_url(request, obj.image.url)


class ProductSpecSerializer(serializers.ModelSerializer):
    """Характеристика товара: name, value."""

    class Meta:
        model = ProductSpec
        fields = ("name", "value")
        read_only_fields = fields


class ProductAutocompleteSerializer(serializers.ModelSerializer):
    """Минимальные поля для автодополнения поиска: id, title, slug, price, главное фото."""

    image = serializers.SerializerMethodField()
    cash_price = serializers.SerializerMethodField()
    non_cash_price = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            "id",
            "title",
            "slug",
            "sku",
            "price",
            "cash_price",
            "non_cash_price",
            "is_serial",
            "image",
        )
        read_only_fields = fields

    def get_cash_price(self, obj) -> str:
        return str(cash_price(obj.price, is_serial=bool(obj.is_serial)))

    def get_non_cash_price(self, obj) -> str:
        return str(non_cash_price(obj.price, is_serial=bool(obj.is_serial)))

    def get_image(self, obj):
        main = obj.images.filter(is_main=True).first()
        if main is None:
            main = self._first_list_image(obj)
        if main and main.image:
            return main.image.url
        return None

    def _first_list_image(self, obj):
        """Главное для карточки: приоритет — is_main; иначе первое фото первого активного цвета."""
        for col in obj.colors.filter(is_active=True).order_by("sort_order"):
            img = (
                obj.images.filter(color_id=col.id, is_main=True).first()
                or obj.images.filter(color_id=col.id).order_by("sort_order", "created_at").first()
            )
            if img:
                return img
        return obj.images.order_by("sort_order", "created_at").first()


class ProductListSerializer(serializers.ModelSerializer):
    """
    Товар для списка: основные поля, главное изображение, категория, discount_percent, available_quantity_total, availability_status.
    """

    images = serializers.SerializerMethodField()
    colors = serializers.SerializerMethodField()
    category = CategorySerializer(read_only=True)
    discount_percent = serializers.SerializerMethodField()
    cash_price = serializers.SerializerMethodField()
    non_cash_price = serializers.SerializerMethodField()
    available_quantity_total = serializers.SerializerMethodField()
    availability_status = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            "id",
            "title",
            "slug",
            "short_description",
            "price",
            "old_price",
            "cash_price",
            "non_cash_price",
            "is_serial",
            "category",
            "images",
            "colors",
            "discount_percent",
            "rating",
            "reviews_count",
            "is_featured",
            "created_at",
            "available_quantity_total",
            "availability_status",
        )
        read_only_fields = fields

    def get_cash_price(self, obj) -> str:
        return str(cash_price(obj.price, is_serial=bool(obj.is_serial)))

    def get_non_cash_price(self, obj) -> str:
        return str(non_cash_price(obj.price, is_serial=bool(obj.is_serial)))

    def get_colors(self, obj):
        """Цвета + превью первого кадра для карточки каталога (без N+1 при prefetch)."""
        imgs = list(obj.images.all())
        # Prefetch уже отдаёт is_active=True — не вызывать .filter() (сброс кэша).
        colors = list(obj.colors.all())
        colors.sort(key=lambda c: (c.sort_order, c.label))
        rows = []
        for col in colors:
            if not col.is_active:
                continue
            cand = [i for i in imgs if i.color_id == col.id]
            cand.sort(key=lambda i: (not i.is_main, i.sort_order or 0, i.created_at))
            thumb = cand[0] if cand else None
            preview = None
            preview_alt = obj.title
            if thumb and thumb.image:
                request = self.context.get("request")
                preview = absolute_media_url(request, thumb.image.url)
                preview_alt = (thumb.alt_text or obj.title)[:255]
            color_base = col.price if col.price is not None else obj.price
            serial = bool(obj.is_serial)
            rows.append(
                {
                    "id": str(col.id),
                    "slug": col.slug,
                    "label": col.label,
                    "hex": col.hex,
                    "sort_order": col.sort_order,
                    "is_active": col.is_active,
                    "price": str(col.price) if col.price is not None else None,
                    "old_price": str(col.old_price) if col.old_price is not None else None,
                    "cash_price": str(cash_price(color_base, is_serial=serial)),
                    "non_cash_price": str(non_cash_price(color_base, is_serial=serial)),
                    "preview_image": preview,
                    "preview_alt": preview_alt,
                }
            )
        return rows

    def get_images(self, obj):
        """Все фото товара для карточки, сгруппированные по цвету (без лимита 10/36)."""
        from apps.products.services.product_images import ordered_product_images

        return [ProductImageSerializer(img, context=self.context).data for img in ordered_product_images(obj)]

    def get_discount_percent(self, obj):
        return obj.discount_percent

    def get_available_quantity_total(self, obj):
        """Сумма available по активным точкам (включая склад/Apple Room)."""
        try:
            from apps.stores.models import Stock

            cache = getattr(obj, "_prefetched_objects_cache", None)
            if cache is not None and "stock_items" in cache:
                return Stock.available_from_stock_rows(obj.stock_items.all())
            return Stock.available_quantity_retail(obj.pk)
        except (AttributeError, Exception):
            return 0

    def get_availability_status(self, obj):
        """Статус наличия: in_stock | out_of_stock."""
        total = self.get_available_quantity_total(obj)
        return "in_stock" if total > 0 else "out_of_stock"


class ProductDetailSerializer(serializers.ModelSerializer):
    """
    Товар для карточки: все поля, изображения, specs, категория, stock, is_in_user_cart.
    """

    images = ProductImageSerializer(many=True, read_only=True)
    colors = ProductColorSerializer(many=True, read_only=True)
    specs = ProductSpecSerializer(many=True, read_only=True)
    category = CategorySerializer(read_only=True)
    discount_percent = serializers.SerializerMethodField()
    cash_price = serializers.SerializerMethodField()
    non_cash_price = serializers.SerializerMethodField()
    stock = serializers.SerializerMethodField()
    internal_warehouse_available = serializers.SerializerMethodField()
    available_quantity_total = serializers.SerializerMethodField()
    availability_status = serializers.SerializerMethodField()
    is_in_user_cart = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            "id",
            "title",
            "slug",
            "sku",
            "onec_code",
            "onec_type",
            "description",
            "short_description",
            "price",
            "old_price",
            "cash_price",
            "non_cash_price",
            "is_serial",
            "category",
            "brand",
            "rating",
            "reviews_count",
            "is_active",
            "is_featured",
            "show_in_popular_now",
            "show_in_todays_products",
            "meta_title",
            "meta_description",
            "images",
            "colors",
            "specs",
            "discount_percent",
            "stock",
            "internal_warehouse_available",
            "available_quantity_total",
            "availability_status",
            "is_in_user_cart",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_discount_percent(self, obj):
        return obj.discount_percent

    def get_cash_price(self, obj) -> str:
        return str(cash_price(obj.price, is_serial=bool(obj.is_serial)))

    def get_non_cash_price(self, obj) -> str:
        return str(non_cash_price(obj.price, is_serial=bool(obj.is_serial)))

    def _public_stock_cached(self, obj):
        cached = getattr(obj, "_block6_public_stock", None)
        if cached is not None:
            return cached
        try:
            from apps.stores.models import Stock

            cache = getattr(obj, "_prefetched_objects_cache", None)
            if cache is not None and "stock_items" in cache:
                rows = Stock.public_stock_rows_from_prefetched(obj.stock_items.all(), product_id=obj.pk)
            else:
                rows = Stock.aggregated_public_stock_for_product(obj.pk)
        except (ImportError, AttributeError):
            rows = []
        setattr(obj, "_block6_public_stock", rows)
        return rows

    def get_stock(self, obj):
        """
        Наличие в активных розничных магазинах (без внутреннего склада).
        Одна запись на магазин: серии суммируются (ONEC-010).
        """
        return self._public_stock_cached(obj)

    def get_internal_warehouse_available(self, obj) -> int:
        """Доступный остаток на tech-sklad отдельной цифрой (не смешивается с retail rows)."""
        try:
            from apps.stores.models import Stock, Store
            from integrations.onec.orders import INTERNAL_WAREHOUSE_SLUG

            internal = Store.objects.filter(
                slug=INTERNAL_WAREHOUSE_SLUG, is_active=True
            ).first()
            if internal is None:
                return 0
            return int(Stock.available_quantity_at_store(obj.pk, internal.pk))
        except (ImportError, AttributeError, TypeError, ValueError):
            return 0

    def get_available_quantity_total(self, obj) -> int:
        """
        Канонический доступный остаток — как ProductListSerializer:
        сумма max(0, qty - reserved) по всем активным точкам (включая tech-sklad).
        Prefetch stock_items (store__is_active=True) → без доп. SQL.
        """
        try:
            from apps.stores.models import Stock

            cache = getattr(obj, "_prefetched_objects_cache", None)
            if cache is not None and "stock_items" in cache:
                return Stock.available_from_stock_rows(obj.stock_items.all())
            return Stock.available_quantity_retail(obj.pk)
        except (AttributeError, Exception):
            return 0

    def get_availability_status(self, obj):
        """Статус наличия: in_stock | out_of_stock по каноническому total."""
        return "in_stock" if self.get_available_quantity_total(obj) > 0 else "out_of_stock"

    def get_is_in_user_cart(self, obj):
        """True, если товар в корзине авторизованного пользователя."""
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return False
        try:
            from apps.cart.models import CartItem

            return CartItem.objects.filter(cart__user=request.user, product=obj).exists()
        except (ImportError, AttributeError):
            return False
