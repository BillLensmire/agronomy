from django.contrib import admin
from django.urls import include, path

from accounts import urls as accounts_urls
from accounts import views as accounts_views
from core import views as core_views
from environment import api as sensor_api
from inputs import views as inputs_views
from knowledge import views as knowledge_views

farm_patterns = [
    path("", core_views.farm_home, name="farm_home"),
    path("", include(accounts_urls.farm_urlpatterns)),
    path("library/", include("library.urls")),
    path("knowledge/", include("knowledge.urls")),
    path("trials/", include("trials.urls")),
    path("alerts/", include("alerts.urls")),
    path("search/", knowledge_views.search_all, name="search"),
    path("garden/", include("garden.urls")),
    path("inputs/", include("inputs.urls")),
    path("copy/<str:kind>/<int:pk>/", inputs_views.copy_to_farm, name="copy_to_farm"),
    path("publish/<str:kind>/<int:pk>/", inputs_views.publish_to_core, name="publish_to_core"),
    path("suggest/<str:kind>/<int:pk>/", inputs_views.suggest_to_core, name="suggest_to_core"),
    path("weather/", include("environment.urls")),
    path("agronomist/", include("agronomist.urls")),
    path("", include("planner.urls")),
]

urlpatterns = [
    path("", accounts_views.home, name="home"),
    path("admin/", admin.site.urls),
    path("accounts/", include(accounts_urls.urlpatterns)),
    path("files/<int:pk>/thumb", core_views.serve_thumb, name="file_thumb"),
    path("files/<int:pk>/<path:name>", core_views.serve_file, name="file"),
    path("manifest.webmanifest", core_views.manifest, name="manifest"),
    path("sw.js", core_views.service_worker, name="service_worker"),
    path("offline/", core_views.offline, name="offline"),
    path("md-preview/", core_views.md_preview, name="md_preview"),
    path("help/", core_views.help_page, name="help"),
    path("help/<slug:page>/", core_views.help_page, name="help_page"),
    path("capture/", include("library.capture_urls")),
    path("core/", include("library.core_urls")),
    path("api/sensors/readings", sensor_api.readings, name="sensor_readings"),
    path("api/sensors/readings/", sensor_api.readings),
    path("f/<slug:farm>/", include(farm_patterns)),
]
