"""
Сервис записи аудита: кто и когда изменил объект в админке.
"""

import json
from typing import Any

from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Model
from django.db.models.fields.files import FieldFile

from apps.audit.models import AuditLog


def _json_safe(value: Any) -> Any:
    """
    Привести changes к JSON: serializer.validated_data содержит экземпляры моделей (FK),
    Decimal, datetime, UUID, файлы — JSONField их не сериализует.
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Model):
        return str(value.pk)
    if isinstance(value, FieldFile):
        return value.name or ""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(v) for v in value]
    try:
        return json.loads(json.dumps(value, cls=DjangoJSONEncoder))
    except TypeError:
        return str(value)


def log_admin_action(
    request,
    action: str,
    model_name: str,
    object_id: str = "",
    object_repr: str = "",
    changes: dict | None = None,
):
    """
    Записать действие сотрудника в AuditLog.
    Вызывать из Admin API после изменения заказа, товара и т.д.
    """
    if not request or not getattr(request, "user", None):
        return
    user = request.user
    if not user.is_authenticated:
        return
    AuditLog.objects.create(
        user=user,
        action=action,
        model_name=model_name,
        object_id=str(object_id),
        object_repr=(object_repr or "")[:255],
        changes=_json_safe(changes or {}),
    )
