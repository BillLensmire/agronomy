"""Sets request.farm / request.membership for URLs under /f/<farm-slug>/.

A user only reaches a farm they are a member of. Superusers may open any farm (as owner).
"""
import re
import zoneinfo

from django.http import Http404
from django.utils import timezone
from django.shortcuts import redirect

from .models import Farm, Membership, Role, User

FARM_URL = re.compile(r"^/f/(?P<slug>[-\w]+)/")


class FarmMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.farm = None
        request.membership = None
        m = FARM_URL.match(request.path_info)
        if m:
            if not request.user.is_authenticated:
                return redirect(f"/accounts/login/?next={request.path}")
            if not request.user.username:  # an account from before usernames: pick one first
                return redirect("/accounts/username/")
            farm = Farm.objects.filter(slug=m.group("slug")).first()
            if farm is None:
                raise Http404("No such farm")
            membership = Membership.objects.filter(user=request.user, farm=farm).first()
            if membership is None:
                if not request.user.is_superuser:
                    raise Http404("No such farm")
                membership = Membership(user=request.user, farm=farm, role=Role.OWNER)  # unsaved: superuser view
            request.farm = farm
            request.membership = membership
            if request.user.last_farm_id != farm.pk:
                User.objects.filter(pk=request.user.pk).update(last_farm=farm)
                request.user.last_farm_id = farm.pk
            try:  # "today", due dates and the reminder sections follow the farm's own clock
                timezone.activate(zoneinfo.ZoneInfo(farm.timezone))
            except (zoneinfo.ZoneInfoNotFoundError, ValueError):
                timezone.deactivate()
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()
