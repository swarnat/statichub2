"""URLs des Portals."""

from django.contrib.auth import views as auth_views
from django.urls import path

from . import editor_views, function_views, node_views, source_views, views

app_name = "portal"

_login_view = auth_views.LoginView.as_view(
    template_name="portal/login.html", redirect_authenticated_user=True
)

urlpatterns = [
    path("domains/<uuid:domain_uuid>/sources/", source_views.sources, name="sources"),
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="portal/login.html", redirect_authenticated_user=True
        ),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", views.dashboard, name="dashboard"),
    path("nodes/", node_views.nodes, name="nodes"),
    path("nodes/<int:pk>/revoke/", node_views.node_revoke, name="node_revoke"),
    path("domains/new/", views.domain_create, name="domain_create"),
    path("domains/<uuid:domain_uuid>/", views.revisions, name="revisions"),
    path(
        "domains/<uuid:domain_uuid>/revisions/<uuid:revision_uuid>/rollback/",
        views.rollback,
        name="rollback",
    ),
    path("domains/<uuid:domain_uuid>/tokens/", views.tokens, name="tokens"),
    path(
        "domains/<uuid:domain_uuid>/tokens/<int:token_id>/revoke/",
        views.token_revoke,
        name="token_revoke",
    ),
    path(
        "domains/<uuid:domain_uuid>/tokens/<int:token_id>/rotate/",
        views.token_rotate,
        name="token_rotate",
    ),
    path("domains/<uuid:domain_uuid>/members/", views.members, name="members"),
    path(
        "domains/<uuid:domain_uuid>/members/<int:membership_id>/update/",
        views.member_update,
        name="member_update",
    ),
    path(
        "domains/<uuid:domain_uuid>/members/<int:membership_id>/remove/",
        views.member_remove,
        name="member_remove",
    ),
    path("domains/<uuid:domain_uuid>/settings/", views.settings_view, name="settings"),
    path("domains/<uuid:domain_uuid>/preview/", views.preview, name="preview"),
    path(
        "domains/<uuid:domain_uuid>/functions/apply/",
        function_views.configuration_apply,
        name="fn_configuration_apply",
    ),
    path(
        "domains/<uuid:domain_uuid>/functions/providers/",
        function_views.provider_save,
        name="fn_provider_save",
    ),
    path(
        "domains/<uuid:domain_uuid>/functions/providers/<int:pk>/toggle/",
        function_views.provider_toggle,
        name="fn_provider_toggle",
    ),
    path("domains/<uuid:domain_uuid>/functions/", views.functions, name="functions"),
    path(
        "domains/<uuid:domain_uuid>/functions/endpoints/",
        function_views.endpoint_save,
        name="fn_endpoint_save",
    ),
    path(
        "domains/<uuid:domain_uuid>/functions/endpoints/<int:pk>/delete/",
        function_views.endpoint_delete,
        name="fn_endpoint_delete",
    ),
    path(
        "domains/<uuid:domain_uuid>/functions/profiles/",
        function_views.profile_save,
        name="fn_profile_save",
    ),
    path(
        "domains/<uuid:domain_uuid>/functions/profiles/<int:pk>/delete/",
        function_views.profile_delete,
        name="fn_profile_delete",
    ),
    path(
        "domains/<uuid:domain_uuid>/functions/secrets/",
        function_views.secret_set,
        name="fn_secret_set",
    ),
    path(
        "domains/<uuid:domain_uuid>/functions/secrets/<int:pk>/toggle/",
        function_views.secret_toggle,
        name="fn_secret_toggle",
    ),
    path(
        "domains/<uuid:domain_uuid>/functions/secrets/<int:pk>/delete/",
        function_views.secret_delete,
        name="fn_secret_delete",
    ),
    path(
        "domains/<uuid:domain_uuid>/functions/routes/",
        function_views.routes_import,
        name="fn_routes_import",
    ),
    path("domains/<uuid:domain_uuid>/stats/", views.stats, name="stats"),
    path(
        "domains/<uuid:domain_uuid>/editor/upload/<str:kind>/",
        editor_views.upload,
        name="editor_upload",
    ),
    path(
        "domains/<uuid:domain_uuid>/editor/upload/<str:kind>/<int:item_id>/",
        editor_views.upload_status,
        name="editor_upload_status",
    ),
    path(
        "domains/<uuid:domain_uuid>/editor/media/<int:media_id>/",
        views.editor_media,
        name="editor_media",
    ),
    path(
        "domains/<uuid:domain_uuid>/editor/shot/<int:shot_id>/<str:kind>/",
        views.editor_shot,
        name="editor_shot",
    ),
    path(
        "domains/<uuid:domain_uuid>/editor/trace/<int:run_id>/<int:entry_id>/",
        views.editor_trace,
        name="editor_trace_entry",
    ),
    path(
        "domains/<uuid:domain_uuid>/editor/trace/<int:run_id>/",
        views.editor_trace,
        name="editor_trace",
    ),
    path("domains/<uuid:domain_uuid>/editor/", views.editor, name="editor"),
    path("domains/<uuid:domain_uuid>/review/", views.review, name="review"),
    path("domains/<uuid:domain_uuid>/review/start/", views.review_start, name="review_start"),
    path("domains/<uuid:domain_uuid>/review/status/", views.review_status, name="review_status"),
    path(
        "domains/<uuid:domain_uuid>/review/expected/", views.review_expected, name="review_expected"
    ),
    path("domains/<uuid:domain_uuid>/review/confirm/", views.review_confirm, name="review_confirm"),
    path("domains/<uuid:domain_uuid>/review/rerun/", views.review_rerun, name="review_rerun"),
    path(
        "domains/<uuid:domain_uuid>/review/pages/<int:page_id>/",
        views.review_page,
        name="review_page",
    ),
    path(
        "domains/<uuid:domain_uuid>/review/shots/<int:shot_id>/<str:kind>.png",
        views.review_image,
        name="review_image",
    ),
    path(
        "domains/<uuid:domain_uuid>/preview/password/renew/",
        views.preview_password_renew,
        name="preview_password_renew",
    ),
    path("domains/<uuid:domain_uuid>/preview/links/", views.share_create, name="share_create"),
    path(
        "domains/<uuid:domain_uuid>/preview/links/<int:link_id>/revoke/",
        views.share_revoke,
        name="share_revoke",
    ),
    path("domains/<uuid:domain_uuid>/preview/approve/", views.draft_approve, name="draft_approve"),
    path("domains/<uuid:domain_uuid>/preview/discard/", views.draft_discard, name="draft_discard"),
]
