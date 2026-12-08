"""
API заявок CRM: отсутствующий товар и анкеты кандидатов.
"""

import hashlib

from django.conf import settings as django_settings
from django.core.cache import cache
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from config.throttling import CrmCreateAnonThrottle

from .serializers import JobApplicationCreateSerializer, MissingProductRequestCreateSerializer
from .tasks import send_missing_product_request_to_crm

_JOB_IDEMPOTENCY_TIMEOUT = getattr(
    django_settings, "JOB_APPLICATION_IDEMPOTENCY_CACHE_TIMEOUT", 86400
)


def _job_idempotency_cache_key(request, raw_key: str) -> str:
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:40]
    # Гость: IP; авторизованный: user id — чтобы ключи не пересекались между людьми.
    if getattr(request, "user", None) is not None and request.user.is_authenticated:
        scope = f"u:{request.user.pk}"
    else:
        scope = f"ip:{(request.META.get('REMOTE_ADDR') or 'unknown')}"
    return f"job_application_idempotency:{scope}:{digest}"


class MissingProductRequestCreateView(APIView):
    """POST: создание заявки на отсутствующий товар (доступно без авторизации)."""

    permission_classes = [AllowAny]
    throttle_classes = [CrmCreateAnonThrottle]
    serializer_class = MissingProductRequestCreateSerializer

    def post(self, request):
        serializer = MissingProductRequestCreateSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        send_missing_product_request_to_crm.delay(str(instance.id))
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class JobApplicationCreateView(APIView):
    """POST: анкета кандидата с страницы «О нас»."""

    permission_classes = [AllowAny]
    throttle_classes = [CrmCreateAnonThrottle]

    def post(self, request):
        idempotency_key = (request.headers.get("X-Idempotency-Key") or "").strip()[:128]
        cache_key = None
        if idempotency_key:
            cache_key = _job_idempotency_cache_key(request, idempotency_key)
            cached = cache.get(cache_key)
            if cached is not None:
                if cached.get("pending"):
                    return Response(
                        {
                            "detail": "Заявка уже отправляется. Повторите через мгновение.",
                            "code": "idempotency_in_progress",
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                return Response(cached["data"], status=cached["status"])
            claimed = cache.add(cache_key, {"pending": True}, timeout=_JOB_IDEMPOTENCY_TIMEOUT)
            if not claimed:
                cached = cache.get(cache_key)
                if cached and not cached.get("pending"):
                    return Response(cached["data"], status=cached["status"])
                return Response(
                    {
                        "detail": "Заявка уже отправляется. Повторите через мгновение.",
                        "code": "idempotency_in_progress",
                    },
                    status=status.HTTP_409_CONFLICT,
                )

        serializer = JobApplicationCreateSerializer(
            data=request.data,
            context={"request": request},
        )
        try:
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
        except Exception:
            if cache_key:
                cache.delete(cache_key)
            raise

        payload = {
            "id": str(instance.id),
            "application_number": instance.application_number,
            "created_at": instance.created_at,
        }
        if cache_key:
            cache.set(
                cache_key,
                {"pending": False, "data": payload, "status": status.HTTP_201_CREATED},
                timeout=_JOB_IDEMPOTENCY_TIMEOUT,
            )
        return Response(payload, status=status.HTTP_201_CREATED)
