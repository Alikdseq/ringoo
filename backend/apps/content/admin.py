"""
Админ-панель контента (задача 2.2.7).
"""

from django.contrib import admin

from .models import Article, News, PageGalleryImage, Review, Tag, VideoReview


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ("name", "slug")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Article)
class ArticleAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "slug",
        "category",
        "author",
        "is_published",
        "published_at",
        "views_count",
        "created_at",
    )
    list_filter = ("is_published", "category", "created_at")
    search_fields = ("title", "slug", "content", "excerpt")
    prepopulated_fields = {"slug": ("title",)}
    raw_id_fields = ("author",)
    readonly_fields = ("id", "views_count", "created_at", "updated_at")
    filter_horizontal = ("tags",)
    date_hierarchy = "published_at"


@admin.register(News)
class NewsAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "slug",
        "category",
        "author",
        "is_published",
        "is_featured",
        "published_at",
        "views_count",
        "created_at",
    )
    list_filter = ("is_published", "is_featured", "category", "created_at")
    search_fields = ("title", "slug", "content", "excerpt")
    prepopulated_fields = {"slug": ("title",)}
    raw_id_fields = ("author",)
    readonly_fields = ("id", "views_count", "created_at", "updated_at")
    filter_horizontal = ("tags",)
    date_hierarchy = "published_at"


@admin.register(PageGalleryImage)
class PageGalleryImageAdmin(admin.ModelAdmin):
    list_display = ("placement", "sort_order", "is_active", "created_at")
    list_filter = ("placement", "is_active")
    ordering = ("placement", "sort_order")


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = (
        "product",
        "user",
        "name",
        "rating",
        "is_approved",
        "is_verified_purchase",
        "order_item",
        "created_at",
    )
    list_filter = ("is_approved", "is_verified_purchase", "rating", "created_at")
    search_fields = (
        "comment",
        "name",
        "email",
        "product__title",
        "order_item__order__order_number",
    )
    raw_id_fields = ("product", "user", "order_item")
    readonly_fields = ("id", "created_at", "updated_at")
    date_hierarchy = "created_at"


@admin.register(VideoReview)
class VideoReviewAdmin(admin.ModelAdmin):
    list_display = (
        "author_name",
        "city",
        "title",
        "sort_order",
        "is_active",
        "created_at",
    )
    list_filter = ("is_active", "created_at")
    search_fields = ("author_name", "city", "title", "quote")
    readonly_fields = ("id", "created_at", "updated_at")
    ordering = ("sort_order", "-created_at")

    def save_model(self, request, obj, form, change):
        # Гарантируем clean() (расширение/размер) до записи файла.
        obj.full_clean()
        super().save_model(request, obj, form, change)

    def delete_model(self, request, obj):
        video_name = obj.video.name if obj.video else ""
        poster_name = obj.poster.name if obj.poster else ""
        video_storage = obj.video.storage if obj.video else None
        poster_storage = obj.poster.storage if obj.poster else None
        super().delete_model(request, obj)
        if video_storage and video_name:
            video_storage.delete(video_name)
        if poster_storage and poster_name:
            poster_storage.delete(poster_name)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self.delete_model(request, obj)
