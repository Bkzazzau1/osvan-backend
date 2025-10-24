from django.urls import path, include
import logging
logger = logging.getLogger(__name__)
urlpatterns = []
try:
    urlpatterns += [path("", include("core.urls"))]
except Exception as e:
    logger.exception("Deferred core.urls import failed: %s", e)
    urlpatterns += []
