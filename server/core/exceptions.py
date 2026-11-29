import logging
from django.db import DatabaseError, OperationalError, IntegrityError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)

try:
    import redis
    REDIS_EXCEPTIONS = (
        redis.exceptions.ConnectionError,
        redis.exceptions.TimeoutError,
        redis.exceptions.RedisError,
    )
except ImportError:
    REDIS_EXCEPTIONS = ()


def custom_exception_handler(exc, context):
    """
    Custom DRF Exception Handler for MeoPhim.
    - Preserves standard DRF handling for APIException subclasses (400, 401, 403, 404, 429, etc.).
    - Catches DatabaseError, OperationalError, IntegrityError and returns clean HTTP 503 JSON,
      without exposing raw SQL or internal tracebacks, while logging full traceback.
    - Catches Redis ConnectionError / TimeoutError and returns clean HTTP 503 JSON.
    - Catches all other unhandled exceptions and returns clean HTTP 500 JSON, logging full traceback.
    """
    # 1. Let DRF handle standard REST exceptions first (ValidationError, AuthenticationFailed, NotFound, etc.)
    response = drf_exception_handler(exc, context)

    if response is not None:
        if response.status_code >= 500:
            view_name = context.get('view', 'unknown')
            logger.error("DRF 5xx exception in view %s: %s", view_name, exc, exc_info=True)
        return response

    # Extract context details for structured logging
    view = context.get('view')
    view_name = view.__class__.__name__ if view and hasattr(view, '__class__') else str(view or 'unknown')
    request = context.get('request')
    path = getattr(request, 'path', 'unknown') if request else 'unknown'
    method = getattr(request, 'method', 'unknown') if request else 'unknown'

    # 2. Database Errors (DatabaseError, OperationalError, IntegrityError)
    if isinstance(exc, (DatabaseError, OperationalError, IntegrityError)):
        logger.error(
            "Database exception during %s %s (view: %s): %s",
            method,
            path,
            view_name,
            exc,
            exc_info=True,
        )
        return Response(
            {
                "detail": "Database service temporarily unavailable",
                "code": "database_error",
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    # 3. Redis / Cache Errors (ConnectionError, TimeoutError, RedisError)
    cache_exceptions = REDIS_EXCEPTIONS + (ConnectionError, TimeoutError)
    if isinstance(exc, cache_exceptions):
        logger.error(
            "Cache/Redis exception during %s %s (view: %s): %s",
            method,
            path,
            view_name,
            exc,
            exc_info=True,
        )
        return Response(
            {
                "detail": "Cache service temporarily unavailable",
                "code": "cache_error",
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    # 4. All other unhandled exceptions -> HTTP 500 Internal Server Error
    logger.error(
        "Unhandled server exception during %s %s (view: %s): %s",
        method,
        path,
        view_name,
        exc,
        exc_info=True,
    )
    return Response(
        {
            "detail": "An unexpected server error occurred.",
            "code": "server_error",
        },
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
