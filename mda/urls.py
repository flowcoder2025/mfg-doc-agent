"""URL configuration (``docs/WEB.md`` has the table). Every pattern needs a login except the
login page and the two fixed files; ``tests/test_web_access.py`` reads this list."""

from django.contrib.auth.views import LoginView
from django.urls import URLPattern, URLResolver, path

from mda.web import views

handler400 = "mda.web.views.bad_request"
handler403 = "mda.web.views.permission_denied"
handler404 = "mda.web.views.not_found"
handler500 = "mda.web.views.server_error"

urlpatterns: list[URLPattern | URLResolver] = [
    path("", views.inbox, name="inbox"),
    path("login/", LoginView.as_view(template_name="login.html"), name="login"),
    path("logout/", views.Logout.as_view(), name="logout"),
    path("upload/", views.upload, name="upload"),
    path("documents/<int:document_id>/", views.review, name="review"),
    path("documents/<int:document_id>/edit/", views.edit, name="edit"),
    path("documents/<int:document_id>/choice/", views.choice, name="choice"),
    path("documents/<int:document_id>/confirmed-qty/", views.confirmed_qty, name="confirmed-qty"),
    path("documents/<int:document_id>/approve/", views.approve, name="approve"),
    path("documents/<int:document_id>/hold/", views.hold, name="hold"),
    path("documents/<int:document_id>/reread/", views.reread, name="reread"),
    path("documents/<int:document_id>/pages/<int:number>/", views.page_image, name="page-image"),
    path("export/inbound.csv", views.export_inbound, name="export-inbound"),
    path("export/outbound.csv", views.export_outbound, name="export-outbound"),
    path("assets/app.css", views.stylesheet, name="stylesheet"),
    path("assets/app.js", views.script, name="script"),
]
