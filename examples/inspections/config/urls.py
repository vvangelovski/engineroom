from django.contrib.auth.views import LoginView, LogoutView
from django.urls import include, path
from django.views.generic import TemplateView
from workorders import after, before


def callers(views, name):
    """The same addresses for the views in plain Django and for those with Engineroom."""
    patterns = [
        path("staff/<slug:slug>/", views.staff_list, name="staff_list"),
        path("staff/<slug:slug>/<int:pk>/", views.staff_inspect, name="staff_inspect"),
        path("contractor/<slug:slug>/", views.contractor_list, name="contractor_list"),
        path(
            "contractor/<slug:slug>/<int:pk>/",
            views.contractor_inspect,
            name="contractor_inspect",
        ),
    ]
    return path(f"{name}/", include((patterns, name)))


urlpatterns = [
    path("", TemplateView.as_view(template_name="workorders/home.html"), name="home"),
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    callers(before, "before"),
    callers(after, "after"),
]
