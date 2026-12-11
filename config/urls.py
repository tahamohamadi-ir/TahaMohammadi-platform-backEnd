"""URL configuration — /admin/ React SPA, /staff/ Django staff HTML, /health/."""

from django.urls import include, path

from apps.api.admin_api import admin_api
from apps.api.admin_spa import serve_admin_ui
from apps.api.api import api
from apps.api.internal_metering import (
    internal_access_evaluate,
    internal_credits_release,
    internal_credits_reserve,
    internal_credits_settle,
)
from apps.api.learning_repo_sync import learning_bundle_sync, learning_roadmap_sync
from apps.content.admin_api import admin_profile_create_sibling, admin_profile_detail
from apps.content.public_api import public_profile_detail, public_profile_list
from apps.health.views import health
from apps.media.views import serve_public_media
from apps.rebuild.views import (
    internal_publication_job_detail,
    internal_publication_job_result,
    rebuild_trigger,
)

urlpatterns = [
    path("preview/", include("apps.content.urls_public_preview")),
    path("health/", health, name="health"),
    path("media/<path:name>", serve_public_media, name="public_media"),
    path(
        "api/v1/internal/publication-jobs/<uuid:job_id>",
        internal_publication_job_detail,
        name="publication_job_internal_detail",
    ),
    path(
        "api/v1/internal/publication-jobs/<uuid:job_id>/result",
        internal_publication_job_result,
        name="publication_job_internal_result",
    ),
    path(
        "api/v1/internal/access/evaluate",
        internal_access_evaluate,
        name="internal_access_evaluate",
    ),
    path(
        "api/v1/internal/credits/reserve",
        internal_credits_reserve,
        name="internal_credits_reserve",
    ),
    path(
        "api/v1/internal/credits/settle",
        internal_credits_settle,
        name="internal_credits_settle",
    ),
    path(
        "api/v1/internal/credits/release",
        internal_credits_release,
        name="internal_credits_release",
    ),
    # Custom React admin SPA (ADR-0026, ADM-1 cutover). More specific staff
    # paths under /staff/ — not under /admin/ — so the SPA catch-all stays simple.
    path("admin/", serve_admin_ui, name="admin_spa"),
    path("admin/<path:spa_path>", serve_admin_ui, name="admin_spa_path"),
    # Django staff HTML: login/MFA fallback + preview + legacy profile editor.
    path("staff/", include("apps.security.urls")),
    path("staff/", include("apps.content.urls_staff")),
    path("api/v1/admin/", admin_api.urls),
    path("api/profiles/<str:locale>", public_profile_list, name="public_profile_list"),
    path(
        "api/profiles/<str:locale>/<slug:slug>",
        public_profile_detail,
        name="public_profile_detail",
    ),
    path(
        "api/admin/profiles/<str:locale>/<slug:slug>",
        admin_profile_detail,
        name="admin_profile_detail",
    ),
    path(
        "api/admin/profiles/<str:locale>/<slug:slug>/siblings/<str:target_locale>",
        admin_profile_create_sibling,
        name="admin_profile_create_sibling",
    ),
    path("api/learning/bundle-sync", learning_bundle_sync, name="learning_bundle_sync"),
    path("api/learning/roadmap-sync", learning_roadmap_sync, name="learning_roadmap_sync"),
    path("api/", api.urls),
    path("rebuild-trigger/", rebuild_trigger, name="rebuild_trigger"),
]
