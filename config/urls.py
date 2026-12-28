from django.urls import path
from routes.views import health, fuel_route
urlpatterns = [path("api/health/", health), path("api/route/", fuel_route)]
