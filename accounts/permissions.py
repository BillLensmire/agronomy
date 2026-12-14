"""Role checks for views under /f/<farm>/."""
from functools import wraps

from django.core.exceptions import PermissionDenied

from .models import ROLE_RANK, Role


def farm_role(min_role=Role.VIEWER):
    """Require membership of request.farm with at least `min_role`."""
    def deco(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            m = getattr(request, "membership", None)
            if m is None or ROLE_RANK[m.role] < ROLE_RANK[min_role]:
                raise PermissionDenied("Your role on this farm does not allow this.")
            return view(request, *args, **kwargs)
        return wrapper
    return deco


def can_edit_shared(request, obj) -> bool:
    """Core rows: curators only. Farm rows: managers of that farm."""
    if obj.farm_id is None:
        return request.user.can_curate()
    m = request.membership
    return bool(m and obj.farm_id == request.farm.pk and m.can_edit)


def require_edit_shared(request, obj):
    if not can_edit_shared(request, obj):
        raise PermissionDenied("Only Core Curators can change Core content. Copy it to your farm to adapt it.")


def require_role(request, min_role):
    m = request.membership
    if m is None or ROLE_RANK[m.role] < ROLE_RANK[min_role]:
        raise PermissionDenied("Your role on this farm does not allow this.")
