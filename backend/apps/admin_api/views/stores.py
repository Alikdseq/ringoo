"""Admin API: Магазины — список, создание, редактирование."""

from rest_framework import serializers, status
from rest_framework.generics import CreateAPIView, ListAPIView, UpdateAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from apps.stores.models import Store, StoreImage
from apps.stores.utils import generate_unique_store_slug
from config.public_urls import absolute_media_url

from ..permissions import RINGOO_GROUP_STORES, admin_permissions


class StoreAdminSerializer(serializers.ModelSerializer):
    slug = serializers.SlugField(required=False, allow_blank=True)

    class Meta:
        model = Store
        fields = (
            "id",
            "name",
            "slug",
            "address",
            "city",
            "phone",
            "email",
            "latitude",
            "longitude",
            "working_hours",
            "description",
            "meta_title",
            "meta_description",
            "is_active",
            "onec_warehouse_id",
            "onec_warehouse_name",
            "is_warehouse",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def create(self, validated_data):
        slug = (validated_data.pop("slug", None) or "").strip()
        if slug:
            validated_data["slug"] = slug
        else:
            validated_data["slug"] = generate_unique_store_slug(validated_data.get("name", ""))
        return super().create(validated_data)

    def update(self, instance, validated_data):
        # Пустой slug в PATCH не затирает существующий (сохраняем старые URL).
        if "slug" in validated_data and not str(validated_data.get("slug") or "").strip():
            validated_data.pop("slug")
        return super().update(instance, validated_data)


class StoreAdminListView(ListAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_STORES)
    queryset = Store.objects.all().order_by("city", "name")
    serializer_class = StoreAdminSerializer
    pagination_class = PageNumberPagination


class StoreAdminCreateView(CreateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_STORES)
    queryset = Store.objects.all()
    serializer_class = StoreAdminSerializer


class StoreAdminUpdateView(UpdateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_STORES)
    queryset = Store.objects.all()
    serializer_class = StoreAdminSerializer
    http_method_names = ["patch", "delete"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"

    def delete(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class StoreImageAdminSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = StoreImage
        fields = (
            "id",
            "store",
            "image",
            "image_url",
            "alt_text",
            "sort_order",
            "is_active",
        )
        read_only_fields = ("id", "image_url", "store")

    def get_image_url(self, obj):
        if not obj.image:
            return None
        request = self.context.get("request")
        return absolute_media_url(request, obj.image.url)


class StoreImageAdminListCreateView(CreateAPIView, ListAPIView):
    """
    GET — все фото выбранного магазина (без пагинации: админка ждёт массив).
    POST — multipart upload поля `image` (+ опционально alt_text/sort_order/is_active).
    """

    permission_classes = admin_permissions(RINGOO_GROUP_STORES)
    serializer_class = StoreImageAdminSerializer
    parser_classes = [MultiPartParser, FormParser]
    pagination_class = None

    def get_queryset(self):
        store_id = self.kwargs.get("pk")
        return StoreImage.objects.filter(store_id=store_id).order_by("sort_order", "id")

    def perform_create(self, serializer):
        store_id = self.kwargs.get("pk")
        store = Store.objects.get(pk=store_id)
        serializer.save(store=store)


class StoreImageAdminUpdateDeleteView(UpdateAPIView):
    """PATCH/DELETE фото магазина: только если image.store_id == store_id из URL."""

    permission_classes = admin_permissions(RINGOO_GROUP_STORES)
    serializer_class = StoreImageAdminSerializer
    http_method_names = ["patch", "delete"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"

    def get_queryset(self):
        return StoreImage.objects.filter(store_id=self.kwargs["store_id"])

    def delete(self, request, *args, **kwargs):
        instance = self.get_object()
        # get_queryset уже сужает по store_id; явная проверка на случай обхода.
        if str(instance.store_id) != str(self.kwargs["store_id"]):
            return Response(status=status.HTTP_404_NOT_FOUND)
        instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
