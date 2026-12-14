from django.conf import settings

ASSET_VERSION = "9"


def app_context(request):
    farm = getattr(request, "farm", None)
    ctx = {"farm": farm, "membership": getattr(request, "membership", None), "asset_version": ASSET_VERSION,
           "fb": farm.base_url if farm else "/", "site_domain": settings.SITE_DOMAIN}
    if farm and "/planner/" in request.path:
        from planner.models import areas_for
        ctx["nav_areas"] = areas_for(farm, personal=False)
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        from accounts.views import my_farms
        ctx["my_farms"] = my_farms(user)
        ctx["can_curate"] = user.can_curate()
    return ctx
