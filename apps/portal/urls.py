"""URLs des Portals."""

from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = "portal"

_login_view = auth_views.LoginView.as_view(
    template_name="portal/login.html", redirect_authenticated_user=True
)

urlpatterns = [
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="portal/login.html", redirect_authenticated_user=True
        ),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", views.dashboard, name="dashboard"),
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
    path("domains/<uuid:domain_uuid>/preview/links/", views.share_create, name="share_create"),
    path(
        "domains/<uuid:domain_uuid>/preview/links/<int:link_id>/revoke/",
        views.share_revoke,
        name="share_revoke",
    ),
    path("domains/<uuid:domain_uuid>/preview/approve/", views.draft_approve, name="draft_approve"),
    path("domains/<uuid:domain_uuid>/preview/discard/", views.draft_discard, name="draft_discard"),
]
