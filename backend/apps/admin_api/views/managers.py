"""Admin API: менеджеры магазинов — CRUD."""

from rest_framework import serializers, status
from rest_framework.generics import CreateAPIView, ListAPIView, UpdateAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from apps.stores.models import Manager
from apps.stores.utils import generate_unique_manager_slug

from ..permissions import RINGOO_GROUP_STORES, admin_permissions


class ManagerAdminSerializer(serializers.ModelSerializer):
    store_name = serializers.CharField(source="store.name", read_only=True)
    # Важно: DRF SlugField по умолчанию allow_unicode=False и отклоняет
    # существующие кириллические slug менеджеров → 400 на любом PATCH (в т.ч. фото).
    slug = serializers.SlugField(
        required=False,
        allow_blank=True,
        allow_unicode=True,
        max_length=255,
    )
    # Флаги очистки слотов (multipart/form-data: "true"/"1").
    clear_photo = serializers.BooleanField(required=False, write_only=True, default=False)
    clear_photo_2 = serializers.BooleanField(required=False, write_only=True, default=False)

    class Meta:
        model = Manager
        fields = (
            "id",
            "name",
            "slug",
            "job_title",
            "bio",
            "photo",
            "photo_2",
            "photo_alt",
            "photo_2_alt",
            "store",
            "store_name",
            "is_active",
            "order",
            "clear_photo",
            "clear_photo_2",
        )
        # Порядок на витрине считается по рейтингу отзывов (блок 10); вручную не задаём.
        read_only_fields = ("id", "store_name", "order")
        extra_kwargs = {
            "photo": {"required": False, "allow_null": True},
            "photo_2": {"required": False, "allow_null": True},
        }

    def validate_store(self, value):
        if value is None:
            raise serializers.ValidationError("Укажите магазин.")
        return value

    def validate_photo(self, value):
        return self._validate_image(value, "photo")

    def validate_photo_2(self, value):
        return self._validate_image(value, "photo_2")

    def _validate_image(self, value, field_name: str):
        if value in (None, ""):
            return value
        content_type = getattr(value, "content_type", "") or ""
        if content_type and not str(content_type).startswith("image/"):
            raise serializers.ValidationError("Допустимы только изображения.")
        # Лимит 5 МБ на файл.
        size = getattr(value, "size", None)
        if size is not None and int(size) > 5 * 1024 * 1024:
            raise serializers.ValidationError("Размер файла не должен превышать 5 МБ.")
        return value

    def create(self, validated_data):
        validated_data.pop("clear_photo", None)
        validated_data.pop("clear_photo_2", None)
        slug = (validated_data.get("slug") or "").strip()
        if not slug:
            validated_data["slug"] = generate_unique_manager_slug(validated_data["name"])
        return super().create(validated_data)

    @staticmethod
    def _safe_delete_manager_image(name: str) -> None:
        """Удалить файл из storage, если он больше никем не используется."""
        if not name:
            return
        from django.db.models import Q

        still_used = Manager.objects.filter(Q(photo=name) | Q(photo_2=name)).exists()
        if still_used:
            return
        try:
            from django.core.files.storage import default_storage

            if default_storage.exists(name):
                default_storage.delete(name)
        except OSError:
            pass

    def update(self, instance, validated_data):
        clear_photo = bool(validated_data.pop("clear_photo", False))
        clear_photo_2 = bool(validated_data.pop("clear_photo_2", False))
        # Важно: ModelSerializer.update pop'ает поля из validated_data —
        # флаги «был файл» снимаем ДО super().update.
        replacing_photo = "photo" in validated_data and validated_data.get("photo") is not None
        replacing_photo_2 = "photo_2" in validated_data and validated_data.get("photo_2") is not None
        old_photo_name = instance.photo.name if instance.photo else ""
        old_photo_2_name = instance.photo_2.name if instance.photo_2 else ""

        slug = validated_data.get("slug")
        if slug is not None and not str(slug).strip():
            validated_data["slug"] = generate_unique_manager_slug(
                validated_data.get("name", instance.name),
                exclude_pk=instance.pk,
            )
        instance = super().update(instance, validated_data)
        changed = False
        cleared_names: list[str] = []
        if clear_photo and not replacing_photo:
            if instance.photo:
                cleared_names.append(instance.photo.name)
            instance.photo = None
            changed = True
        if clear_photo_2 and not replacing_photo_2:
            if instance.photo_2:
                cleared_names.append(instance.photo_2.name)
            instance.photo_2 = None
            changed = True
        if changed:
            instance.save(update_fields=["photo", "photo_2"])
            for name in cleared_names:
                self._safe_delete_manager_image(name)

        # При замене удаляем старый файл, если он больше не привязан.
        if replacing_photo and old_photo_name and (
            not instance.photo or instance.photo.name != old_photo_name
        ):
            self._safe_delete_manager_image(old_photo_name)
        if replacing_photo_2 and old_photo_2_name and (
            not instance.photo_2 or instance.photo_2.name != old_photo_2_name
        ):
            self._safe_delete_manager_image(old_photo_2_name)
        return instance


class ManagerAdminListView(ListAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_STORES)
    serializer_class = ManagerAdminSerializer
    pagination_class = PageNumberPagination
    parser_classes = [MultiPartParser, FormParser]

    def get_queryset(self):
        qs = Manager.objects.select_related("store").order_by("store__city", "order", "name")
        store_id = self.request.query_params.get("store", "").strip()
        if store_id:
            qs = qs.filter(store_id=store_id)
        is_active = self.request.query_params.get("is_active")
        if is_active is not None:
            if str(is_active).lower() in ("true", "1", "yes"):
                qs = qs.filter(is_active=True)
            elif str(is_active).lower() in ("false", "0", "no"):
                qs = qs.filter(is_active=False)
        search = self.request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(name__icontains=search)
        return qs


class ManagerAdminCreateView(CreateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_STORES)
    queryset = Manager.objects.all()
    serializer_class = ManagerAdminSerializer
    parser_classes = [MultiPartParser, FormParser]


class ManagerAdminUpdateDeleteView(UpdateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_STORES)
    queryset = Manager.objects.all()
    serializer_class = ManagerAdminSerializer
    http_method_names = ["patch", "delete"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"
    parser_classes = [MultiPartParser, FormParser]

    def delete(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
