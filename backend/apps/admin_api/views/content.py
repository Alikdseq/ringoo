"""Admin API: Tag, Article, News — список и CRUD; Review / ManagerRating / VideoReview."""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers, status
from rest_framework.generics import (
    CreateAPIView,
    DestroyAPIView,
    ListAPIView,
    RetrieveAPIView,
    UpdateAPIView,
)
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.content.models import Article, News, PageGalleryImage, Review, Tag, VideoReview
from apps.content.static_site_assets import import_legacy_video_reviews, import_static_page_gallery
from apps.orders.models import ManagerRating

from ..permissions import RINGOO_GROUP_CONTENT, admin_permissions


class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ("id", "name", "slug")


class ArticleListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Article
        fields = ("id", "title", "slug", "category", "is_published", "published_at", "created_at")


class ArticleAdminSerializer(serializers.ModelSerializer):
    tags = serializers.PrimaryKeyRelatedField(queryset=Tag.objects.all(), many=True, required=False)

    class Meta:
        model = Article
        fields = (
            "id",
            "title",
            "slug",
            "content",
            "excerpt",
            "image",
            "author",
            "category",
            "tags",
            "is_published",
            "published_at",
            "meta_title",
            "meta_description",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "author", "created_at", "updated_at")


class NewsListSerializer(serializers.ModelSerializer):
    class Meta:
        model = News
        fields = ("id", "title", "slug", "category", "is_published", "is_featured", "published_at", "created_at")


class NewsAdminSerializer(serializers.ModelSerializer):
    tags = serializers.PrimaryKeyRelatedField(queryset=Tag.objects.all(), many=True, required=False)

    class Meta:
        model = News
        fields = (
            "id",
            "title",
            "slug",
            "content",
            "excerpt",
            "image",
            "author",
            "category",
            "tags",
            "is_published",
            "is_featured",
            "published_at",
            "meta_title",
            "meta_description",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "author", "created_at", "updated_at")


class ReviewSerializer(serializers.ModelSerializer):
    """Админский список оценок товаров: товар, заказ, автор (SEC-002: email для content)."""

    product_title = serializers.CharField(source="product.title", read_only=True)
    product_slug = serializers.CharField(source="product.slug", read_only=True)
    order_id = serializers.SerializerMethodField()
    order_number = serializers.SerializerMethodField()
    author_name = serializers.SerializerMethodField()

    class Meta:
        model = Review
        fields = (
            "id",
            "product",
            "product_title",
            "product_slug",
            "user",
            "name",
            "author_name",
            "email",
            "rating",
            "comment",
            "is_approved",
            "is_verified_purchase",
            "order_id",
            "order_number",
            "order_item",
            "created_at",
        )

    def get_order_id(self, obj):
        if obj.order_item_id and obj.order_item is not None:
            return str(obj.order_item.order_id)
        return None

    def get_order_number(self, obj):
        if obj.order_item_id and obj.order_item is not None:
            return obj.order_item.order.order_number
        return None

    def get_author_name(self, obj) -> str:
        if obj.name and obj.name.strip():
            return obj.name.strip()
        user = obj.user
        if user is None:
            return "—"
        full = (user.get_full_name() or "").strip()
        if full:
            return full
        return getattr(user, "username", None) or getattr(user, "email", None) or "—"


class ReviewModerationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Review
        fields = ("is_approved",)


class TagAdminListView(ListAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = Tag.objects.all().order_by("name")
    serializer_class = TagSerializer
    pagination_class = None


class ArticleAdminListView(ListAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = Article.objects.all().order_by("-created_at")
    serializer_class = ArticleListSerializer
    pagination_class = PageNumberPagination


class ArticleAdminCreateView(CreateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = Article.objects.all()
    serializer_class = ArticleAdminSerializer

    def perform_create(self, serializer):
        user = self.request.user if self.request.user and self.request.user.is_authenticated else None
        serializer.save(author=user)


class ArticleAdminUpdateDeleteView(RetrieveAPIView, UpdateAPIView):
    """GET (полный объект для edit) / PATCH / DELETE."""

    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = Article.objects.prefetch_related("tags").all()
    serializer_class = ArticleAdminSerializer
    http_method_names = ["get", "patch", "delete"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"

    def delete(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class NewsAdminListView(ListAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = News.objects.all().order_by("-created_at")
    serializer_class = NewsListSerializer
    pagination_class = PageNumberPagination


class NewsAdminCreateView(CreateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = News.objects.all()
    serializer_class = NewsAdminSerializer

    def perform_create(self, serializer):
        user = self.request.user if self.request.user and self.request.user.is_authenticated else None
        serializer.save(author=user)


class NewsAdminUpdateDeleteView(RetrieveAPIView, UpdateAPIView):
    """GET (полный объект для edit) / PATCH / DELETE."""

    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = News.objects.prefetch_related("tags").all()
    serializer_class = NewsAdminSerializer
    http_method_names = ["get", "patch", "delete"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"

    def delete(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ReviewAdminListView(ListAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = Review.objects.select_related(
        "product",
        "user",
        "order_item",
        "order_item__order",
    ).order_by("-created_at")
    serializer_class = ReviewSerializer
    pagination_class = PageNumberPagination

    def get_queryset(self):
        from django.db.models import Q
        from django.utils.dateparse import parse_date

        qs = super().get_queryset()
        approved = self.request.query_params.get("is_approved")
        if approved is not None:
            if str(approved).lower() in ("true", "1", "yes"):
                qs = qs.filter(is_approved=True)
            elif str(approved).lower() in ("false", "0", "no"):
                qs = qs.filter(is_approved=False)

        rating = self.request.query_params.get("rating")
        if rating not in (None, ""):
            try:
                qs = qs.filter(rating=int(rating))
            except (TypeError, ValueError):
                pass

        verified = self.request.query_params.get("is_verified_purchase")
        if verified is not None:
            if str(verified).lower() in ("true", "1", "yes"):
                qs = qs.filter(is_verified_purchase=True)
            elif str(verified).lower() in ("false", "0", "no"):
                qs = qs.filter(is_verified_purchase=False)

        search = (self.request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(product__title__icontains=search)
                | Q(name__icontains=search)
                | Q(user__username__icontains=search)
                | Q(user__email__icontains=search)
                | Q(user__first_name__icontains=search)
                | Q(user__last_name__icontains=search)
                | Q(comment__icontains=search)
                | Q(order_item__order__order_number__icontains=search)
            )

        date_from = (self.request.query_params.get("date_from") or "").strip()
        if date_from:
            d_from = parse_date(date_from)
            if d_from:
                qs = qs.filter(created_at__date__gte=d_from)

        date_to = (self.request.query_params.get("date_to") or "").strip()
        if date_to:
            d_to = parse_date(date_to)
            if d_to:
                qs = qs.filter(created_at__date__lte=d_to)

        return qs


class ReviewAdminUpdateView(UpdateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = Review.objects.all()
    serializer_class = ReviewModerationSerializer
    http_method_names = ["patch", "delete"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"

    def delete(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ManagerRatingAdminSerializer(serializers.ModelSerializer):
    """Отзывы о менеджерах — то, что публикуется на «О нас»."""

    order_number = serializers.CharField(source="order.order_number", read_only=True)
    manager_name = serializers.SerializerMethodField()
    store_name = serializers.SerializerMethodField()
    author_name = serializers.SerializerMethodField()

    class Meta:
        model = ManagerRating
        fields = (
            "id",
            "order",
            "order_number",
            "manager",
            "manager_name",
            "store_name",
            "author_name",
            "rating",
            "comment",
            "created_at",
        )
        read_only_fields = fields

    def get_manager_name(self, obj):
        return obj.manager.name if obj.manager_id else None

    def get_store_name(self, obj):
        if not obj.manager_id:
            return None
        store = getattr(obj.manager, "store", None)
        return store.name if store else None

    def get_author_name(self, obj):
        order = getattr(obj, "order", None)
        if not order:
            return None
        name = (getattr(order, "full_name", None) or "").strip()
        return name or None


class ManagerRatingAdminListView(ListAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    serializer_class = ManagerRatingAdminSerializer
    pagination_class = PageNumberPagination

    def get_queryset(self):
        return ManagerRating.objects.select_related(
            "order", "manager", "manager__store"
        ).order_by("-created_at")


class ManagerRatingAdminDeleteView(DestroyAPIView):
    """DELETE — удаление отзыва о менеджере (пропадает с витрины ratings-summary)."""

    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = ManagerRating.objects.all()
    lookup_url_kwarg = "pk"
    lookup_field = "pk"


class VideoReviewAdminSerializer(serializers.ModelSerializer):
    class Meta:
        model = VideoReview
        fields = (
            "id",
            "title",
            "author_name",
            "city",
            "quote",
            "video",
            "poster",
            "sort_order",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def _full_clean_or_raise(self, instance: VideoReview) -> None:
        try:
            instance.full_clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict or exc.messages) from exc

    def create(self, validated_data):
        instance = VideoReview(**validated_data)
        self._full_clean_or_raise(instance)
        try:
            instance.save()
        except Exception:
            # Не оставляем файл в MEDIA без записи в БД.
            for field_name in ("video", "poster"):
                field = getattr(instance, field_name, None)
                if not field:
                    continue
                try:
                    field.delete(save=False)
                except Exception:
                    pass
            raise
        return instance

    def update(self, instance, validated_data):
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        self._full_clean_or_raise(instance)
        instance.save()
        return instance


class VideoReviewAdminListView(ListAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    serializer_class = VideoReviewAdminSerializer
    pagination_class = PageNumberPagination
    parser_classes = [MultiPartParser, FormParser]

    def get_queryset(self):
        return VideoReview.objects.all().order_by("sort_order", "-created_at")


class VideoReviewAdminCreateView(CreateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = VideoReview.objects.all()
    serializer_class = VideoReviewAdminSerializer
    parser_classes = [MultiPartParser, FormParser]


class VideoReviewAdminUpdateDeleteView(UpdateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = VideoReview.objects.all()
    serializer_class = VideoReviewAdminSerializer
    http_method_names = ["get", "patch", "delete"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request, *args, **kwargs):
        instance = self.get_object()
        return Response(self.get_serializer(instance).data)

    def delete(self, request, *args, **kwargs):
        instance = self.get_object()
        for field_name in ("video", "poster"):
            field = getattr(instance, field_name, None)
            if not field:
                continue
            try:
                field.close()
            except Exception:
                pass
            try:
                field.delete(save=False)
            except OSError:
                # WinError 32: файл ещё удерживается процессом; запись удаляем всё равно.
                pass
        instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class VideoReviewAdminImportLegacyView(APIView):
    """POST — импорт видео из frontend/public/otzivi в VideoReview."""

    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)

    def post(self, request):
        result = import_legacy_video_reviews()
        status_code = (
            status.HTTP_200_OK
            if not result["errors"] or result["created"] or result["skipped"]
            else status.HTTP_400_BAD_REQUEST
        )
        return Response(result, status=status_code)


class PageGalleryAdminSerializer(serializers.ModelSerializer):
    class Meta:
        model = PageGalleryImage
        fields = (
            "id",
            "placement",
            "image",
            "alt_text",
            "sort_order",
            "is_active",
            "created_at",
        )
        read_only_fields = ("id", "created_at")


class PageGalleryAdminListView(ListAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    serializer_class = PageGalleryAdminSerializer
    pagination_class = PageNumberPagination
    parser_classes = [MultiPartParser, FormParser]

    def get_queryset(self):
        qs = PageGalleryImage.objects.all().order_by("placement", "sort_order", "id")
        placement = self.request.query_params.get("placement", "").strip()
        if placement:
            qs = qs.filter(placement=placement)
        return qs


class PageGalleryAdminCreateView(CreateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = PageGalleryImage.objects.all()
    serializer_class = PageGalleryAdminSerializer
    parser_classes = [MultiPartParser, FormParser]


class PageGalleryAdminImportStaticView(APIView):
    """POST — импорт фото из frontend/public/magazins в PageGalleryImage."""

    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)

    def post(self, request):
        result = import_static_page_gallery()
        status_code = (
            status.HTTP_200_OK
            if not result["errors"] or result["created"] or result["skipped"]
            else status.HTTP_400_BAD_REQUEST
        )
        return Response(result, status=status_code)


class PageGalleryAdminUpdateDeleteView(UpdateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CONTENT)
    queryset = PageGalleryImage.objects.all()
    serializer_class = PageGalleryAdminSerializer
    http_method_names = ["patch", "delete"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"
    parser_classes = [MultiPartParser, FormParser]

    def delete(self, request, *args, **kwargs):
        instance = self.get_object()
        image_name = instance.image.name if instance.image else ""
        shared = False
        if image_name:
            shared = (
                PageGalleryImage.objects.filter(image=image_name)
                .exclude(pk=instance.pk)
                .exists()
            )
        if instance.image and not shared:
            try:
                instance.image.close()
            except Exception:
                pass
            try:
                instance.image.delete(save=False)
            except OSError:
                pass
        instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
