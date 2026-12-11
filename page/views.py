"""Thin HTTP layer: auth, rate limit, JSON in/out. The logic is in app/api.py."""

import hmac
import json
import logging

from django.http import FileResponse, HttpRequest, JsonResponse

from app import api, config
from .ratelimit import RateLimiter

log = logging.getLogger("page")
limiter = RateLimiter(config.RATE_LIMIT_PER_MINUTE)


def _client(request: HttpRequest) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    return forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR", "unknown")


def _denied(request: HttpRequest) -> JsonResponse | None:
    if config.ADMIN_TOKEN:
        given = request.headers.get("X-Admin-Token") or request.headers.get("Authorization", "").removeprefix("Bearer ")
        if not hmac.compare_digest(given.encode(), config.ADMIN_TOKEN.encode()):
            return JsonResponse({"detail": "Missing or wrong admin token."}, status=401)
    if not limiter.allow(_client(request)):
        return JsonResponse({"detail": "Too many requests, slow down."}, status=429)
    return None


def _body(request: HttpRequest) -> dict:
    if "application/json" not in request.headers.get("Content-Type", ""):
        raise api.ApiError(415, "Send application/json.")
    try:
        data = json.loads(request.body or b"{}")
    except json.JSONDecodeError as error:
        raise api.ApiError(400, "Body is not valid JSON.") from error
    if not isinstance(data, dict):
        raise api.ApiError(400, "Body must be a JSON object.")
    return data


def _handle(request: HttpRequest, methods: tuple[str, ...], work) -> JsonResponse:
    if request.method not in methods:
        return JsonResponse({"detail": "Method not allowed."}, status=405)
    denied = _denied(request)
    if denied:
        return denied
    try:
        return JsonResponse(work(), safe=False)
    except api.ApiError as error:
        return JsonResponse({"detail": error.detail}, status=error.status)
    except Exception:
        log.exception("unhandled error on %s", request.path)
        return JsonResponse({"detail": "Internal error."}, status=500)


def index(request: HttpRequest) -> FileResponse:
    return FileResponse(open(config.STATIC_DIR / "index.html", "rb"), content_type="text/html; charset=utf-8")


def healthz(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"status": "ok"})


def state(request): return _handle(request, ("GET",), api.state)
def calls(request): return _handle(request, ("GET",), lambda: api.list_calls())
def call_detail(request, call_id): return _handle(request, ("GET",), lambda: api.get_call(call_id))
def preferences(request): return _handle(request, ("GET",), api.list_preferences)
def job_run(request): return _handle(request, ("POST",), lambda: api.run_job(force=bool(_body(request).get("force"))))
def call_start(request): return _handle(request, ("POST",), lambda: api.start_call(_body(request)))
def call_turn(request, call_id): return _handle(request, ("POST",), lambda: api.call_turn(call_id, _body(request)))
def call_end(request, call_id): return _handle(request, ("POST",), lambda: api.end_call(call_id))


def numbers(request):
    if request.method == "POST":
        return _handle(request, ("POST",), lambda: api.add_number(_body(request)))
    return _handle(request, ("GET",), lambda: api.state()["numbers"])
