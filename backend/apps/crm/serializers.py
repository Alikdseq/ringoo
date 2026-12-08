"""
Сериализаторы CRM (заявки на отсутствующий товар и анкеты кандидатов).
"""

from rest_framework import serializers

from .models import JobApplication, MissingProductRequest


class MissingProductRequestCreateSerializer(serializers.ModelSerializer):
    """Создание заявки на отсутствующий товар."""

    consent_personal_data = serializers.BooleanField(write_only=True, required=True)
    consent_marketing = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = MissingProductRequest
        fields = (
            "id",
            "product_name",
            "contact_name",
            "contact_phone",
            "contact_email",
            "comment",
            "consent_personal_data",
            "consent_marketing",
        )
        read_only_fields = ("id",)

    def validate_consent_personal_data(self, value):
        if not value:
            raise serializers.ValidationError("Необходимо согласие на обработку персональных данных.")
        return value

    def create(self, validated_data):
        consent_marketing = bool(validated_data.pop("consent_marketing", False))
        validated_data.pop("consent_personal_data", None)
        request = self.context.get("request")
        user = None
        if request and request.user.is_authenticated:
            user = request.user
            validated_data["user"] = user
        instance = super().create(validated_data)
        if request:
            from apps.users.consent import record_consent
            from apps.users.models import ConsentRecord

            lead_type = (
                ConsentRecord.TYPE_NEWSLETTER
                if (instance.product_name or "").startswith("Подписка")
                else ConsentRecord.TYPE_CRM_LEAD
            )
            record_consent(request, lead_type, user=user)
            if consent_marketing:
                record_consent(request, ConsentRecord.TYPE_MARKETING, user=user)
        return instance


class JobApplicationCreateSerializer(serializers.ModelSerializer):
    """Публичная подача анкеты кандидата."""

    consent_personal_data = serializers.BooleanField(write_only=True, required=True)
    accuracy_confirmed = serializers.BooleanField(required=True)

    class Meta:
        model = JobApplication
        fields = (
            "id",
            "application_number",
            "position",
            "full_name",
            "birth_date",
            "phone",
            "email",
            "address",
            "education",
            "last_job",
            "sales_experience",
            "pc_skills",
            "desired_schedule",
            "desired_salary",
            "ready_shift_weekends",
            "available_from",
            "vacancy_source",
            "accuracy_confirmed",
            "consent_personal_data",
            "created_at",
        )
        read_only_fields = ("id", "application_number", "created_at", "position")

    def validate_consent_personal_data(self, value):
        if not value:
            raise serializers.ValidationError(
                "Необходимо согласие на обработку персональных данных."
            )
        return value

    def validate_accuracy_confirmed(self, value):
        if not value:
            raise serializers.ValidationError(
                "Подтвердите достоверность указанных сведений."
            )
        return value

    def validate_full_name(self, value):
        value = (value or "").strip()
        if len(value) < 3:
            raise serializers.ValidationError("Укажите ФИО полностью.")
        return value

    def validate_phone(self, value):
        value = (value or "").strip()
        digits = "".join(ch for ch in value if ch.isdigit())
        if len(digits) < 10:
            raise serializers.ValidationError("Укажите корректный телефон.")
        return value

    def create(self, validated_data):
        validated_data.pop("consent_personal_data", None)
        request = self.context.get("request")
        instance = super().create(validated_data)
        if request:
            from apps.users.consent import record_consent
            from apps.users.models import ConsentRecord

            user = request.user if request.user.is_authenticated else None
            record_consent(request, ConsentRecord.TYPE_CRM_LEAD, user=user)
        return instance


class JobApplicationSerializer(serializers.ModelSerializer):
    """Чтение анкеты в админке."""

    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = JobApplication
        fields = (
            "id",
            "application_number",
            "position",
            "full_name",
            "birth_date",
            "phone",
            "email",
            "address",
            "education",
            "last_job",
            "sales_experience",
            "pc_skills",
            "desired_schedule",
            "desired_salary",
            "ready_shift_weekends",
            "available_from",
            "vacancy_source",
            "accuracy_confirmed",
            "status",
            "status_display",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class JobApplicationStatusUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobApplication
        fields = ("status",)
