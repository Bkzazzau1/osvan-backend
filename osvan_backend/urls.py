# osvan_backend/urls.py
from django.contrib import admin
from django.urls import path, include
from django.http import JsonResponse
from django.conf import settings
from django.conf.urls.static import static

def index(request):
    return JsonResponse({
        "message": "Welcome to the Osvan Fintech API",
        "version": "v1",
        "status": "running"
    })

def healthz(request):
    return JsonResponse({"ok": True, "status": "healthy"})

urlpatterns = [
    path("", index),                      # Root endpoint
    path("healthz/", healthz),            # Simple health check
    # ✅ Add API health (both v1 and non-v1) BEFORE including core.urls
    path("api/health/", healthz),
    path("api/v1/health/", healthz),

    path("admin/", admin.site.urls),
    path("api/", include("core.urls")),   # Core app routes
]

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
