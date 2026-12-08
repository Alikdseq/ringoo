"""
Админка заявок CRM.
"""

from django.contrib import admin

from .models import JobApplication, MissingProductRequest


@admin.register(MissingProductRequest)
class MissingProductRequestAdmin(admin.ModelAdmin):
    list_display = ("product_name", "contact_name", "contact_phone", "status", "created_at")
    list_filter = ("status", "created_at")
    search_fields = ("product_name", "contact_name", "contact_phone", "contact_email")
    readonly_fields = ("id", "created_at")


@admin.register(JobApplication)
class JobApplicationAdmin(admin.ModelAdmin):
    list_display = (
        "application_number",
        "full_name",
        "phone",
        "status",
        "created_at",
    )
    list_filter = ("status", "created_at")
    search_fields = ("application_number", "full_name", "phone", "email")
    readonly_fields = ("id", "application_number", "created_at", "updated_at")
