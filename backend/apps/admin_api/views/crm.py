"""Admin API: CRM — заявки «Не нашли товар» и анкеты кандидатов."""

from django.db.models import Q
from django.http import HttpResponse
from rest_framework import serializers
from rest_framework.generics import ListAPIView, RetrieveAPIView, UpdateAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.views import APIView

from apps.audit.services import log_admin_action
from apps.crm.job_document import render_job_application_html
from apps.crm.models import JobApplication, MissingProductRequest
from apps.crm.serializers import (
    JobApplicationSerializer,
    JobApplicationStatusUpdateSerializer,
)

from ..permissions import RINGOO_GROUP_CRM, admin_permissions


class MissingProductRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = MissingProductRequest
        fields = (
            "id",
            "product_name",
            "contact_name",
            "contact_phone",
            "contact_email",
            "comment",
            "status",
            "created_at",
        )
        read_only_fields = (
            "id",
            "product_name",
            "contact_name",
            "contact_phone",
            "contact_email",
            "comment",
            "created_at",
        )


class MissingProductRequestAdminUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = MissingProductRequest
        fields = ("status",)


class MissingProductRequestAdminListView(ListAPIView):
    """
    GET /api/v1/admin/crm/requests/ — список заявок.
    Параметры: ?status=new|processed|closed
    Доступ: staff.
    """

    permission_classes = admin_permissions(RINGOO_GROUP_CRM)
    serializer_class = MissingProductRequestSerializer
    pagination_class = PageNumberPagination

    def get_queryset(self):
        qs = MissingProductRequest.objects.all().order_by("-created_at")
        st = (self.request.query_params.get("status") or "").strip()
        if st:
            qs = qs.filter(status=st)
        return qs


class MissingProductRequestAdminDetailView(RetrieveAPIView):
    """
    GET /api/v1/admin/crm/requests/{id}/ — детали заявки.
    Доступ: staff.
    """

    permission_classes = admin_permissions(RINGOO_GROUP_CRM)
    queryset = MissingProductRequest.objects.all()
    serializer_class = MissingProductRequestSerializer
    lookup_url_kwarg = "pk"
    lookup_field = "pk"


class MissingProductRequestAdminUpdateView(UpdateAPIView):
    """
    PATCH /api/v1/admin/crm/requests/{id}/ — смена статуса.
    Доступ: staff.
    """

    permission_classes = admin_permissions(RINGOO_GROUP_CRM)
    queryset = MissingProductRequest.objects.all()
    serializer_class = MissingProductRequestAdminUpdateSerializer
    http_method_names = ["patch"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"

    def perform_update(self, serializer):
        instance = self.get_object()
        old_status = instance.status
        serializer.save()
        if old_status != serializer.instance.status:
            log_admin_action(
                self.request,
                action="update",
                model_name="MissingProductRequest",
                object_id=str(serializer.instance.pk),
                object_repr=str(serializer.instance),
                changes={"status": {"from": old_status, "to": serializer.instance.status}},
            )


class JobApplicationAdminListView(ListAPIView):
    """GET /api/v1/admin/crm/job-applications/"""

    permission_classes = admin_permissions(RINGOO_GROUP_CRM)
    serializer_class = JobApplicationSerializer
    pagination_class = PageNumberPagination

    def get_queryset(self):
        qs = JobApplication.objects.all().order_by("-created_at")
        st = (self.request.query_params.get("status") or "").strip()
        if st:
            qs = qs.filter(status=st)
        search = (self.request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(full_name__icontains=search)
                | Q(phone__icontains=search)
                | Q(application_number__icontains=search)
                | Q(email__icontains=search)
            )
        return qs


class JobApplicationAdminDetailView(RetrieveAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CRM)
    queryset = JobApplication.objects.all()
    serializer_class = JobApplicationSerializer
    lookup_url_kwarg = "pk"
    lookup_field = "pk"


class JobApplicationAdminUpdateView(UpdateAPIView):
    permission_classes = admin_permissions(RINGOO_GROUP_CRM)
    queryset = JobApplication.objects.all()
    serializer_class = JobApplicationStatusUpdateSerializer
    http_method_names = ["patch"]
    lookup_url_kwarg = "pk"
    lookup_field = "pk"

    def perform_update(self, serializer):
        instance = self.get_object()
        old_status = instance.status
        serializer.save()
        if old_status != serializer.instance.status:
            log_admin_action(
                self.request,
                action="update",
                model_name="JobApplication",
                object_id=str(serializer.instance.pk),
                object_repr=str(serializer.instance),
                changes={"status": {"from": old_status, "to": serializer.instance.status}},
            )


class JobApplicationAdminDownloadView(APIView):
    """GET /api/v1/admin/crm/job-applications/{id}/download/ — PDF (по умолчанию) или HTML."""

    permission_classes = admin_permissions(RINGOO_GROUP_CRM)

    def get(self, request, pk):
        from apps.crm.job_document import render_job_application_pdf

        app = JobApplication.objects.filter(pk=pk).first()
        if app is None:
            return HttpResponse("Not found", status=404)

        # Не использовать query ?format= — DRF трактует его как content negotiation.
        fmt = (
            request.query_params.get("file_format")
            or request.query_params.get("as")
            or "pdf"
        ).strip().lower()
        if fmt == "html":
            html = render_job_application_html(app)
            response = HttpResponse(html, content_type="text/html; charset=utf-8")
            filename = f"anketa-{app.application_number}.html"
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            return response

        pdf = render_job_application_pdf(app)
        response = HttpResponse(pdf, content_type="application/pdf")
        filename = f"anketa-{app.application_number}.pdf"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
