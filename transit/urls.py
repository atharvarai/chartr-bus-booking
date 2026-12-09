from django.urls import path

from . import views

urlpatterns = [
    path("routes/", views.RouteListView.as_view(), name="route-list"),
    path("routes/<int:pk>/", views.RouteDetailView.as_view(), name="route-detail"),
    path("routes/<int:pk>/fare/", views.FareView.as_view(), name="route-fare"),
]
