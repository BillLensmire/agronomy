"""Small list / add / edit / delete engine for the many record types (beds, tests, harvests, materials…).

Every view is farm-scoped: querysets are filtered to request.farm (and Core rows where the model is
shared), and every foreign-key choice offered in a form is filtered the same way, so one farm can
never see or pick another farm's rows.
"""
from dataclasses import dataclass, field

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import models, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import path
from django.utils.decorators import method_decorator

from accounts.models import ROLE_RANK, Role

from .models import CoreOrFarm, FarmScoped, StoredFile

PUBLISH_KINDS = ("materials", "suppliers", "crops", "varieties", "applicators")  # Crud slugs curators can publish to Core


def scoped_queryset(model, farm):
    if issubclass(model, CoreOrFarm):
        return model.objects.visible_to(farm)
    if issubclass(model, FarmScoped):
        return model.objects.for_farm(farm)
    return model.objects.all()


def scope_form_fields(form, farm):
    """Limit every FK/M2M choice to this farm (+ Core for shared models)."""
    for f in form.fields.values():
        qs = getattr(f, "queryset", None)
        if qs is None:
            continue
        model = qs.model
        if model is StoredFile:
            f.queryset = StoredFile.objects.filter(farm=farm)
        elif issubclass(model, (CoreOrFarm, FarmScoped)):
            f.queryset = scoped_queryset(model, farm)
        elif model.__name__ == "User":
            f.queryset = model.objects.filter(memberships__farm=farm, is_superuser=False)


def style_widgets(form):
    for f in form.fields.values():
        w = f.widget
        if isinstance(f, forms.DateField) and not isinstance(f, forms.DateTimeField):
            w.input_type = "date"
            w.format = "%Y-%m-%d"
        elif isinstance(f, forms.TimeField):
            w.input_type = "time"
            w.format = "%H:%M"
        elif isinstance(f, forms.DateTimeField):
            f.widget = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
        if isinstance(w, forms.Textarea):
            w.attrs.setdefault("rows", 4)
            if "markdown" in str(f.help_text).lower():
                w.attrs["data-md"] = "1"


class FarmModelForm(forms.ModelForm):
    def __init__(self, *args, farm=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.farm = farm
        scope_form_fields(self, farm)
        style_widgets(self)


@dataclass
class Crud:
    model: type
    slug: str                      # URL segment, e.g. "beds"
    title: str                     # plural, e.g. "Beds"
    fields: list
    columns: list                  # [(label, attr or callable)]
    singular: str = ""
    edit_role: str = Role.MANAGER
    add_role: str = ""             # defaults to edit_role
    icon: str = ""
    intro: str = ""
    order_by: tuple = ()
    search_fields: tuple = ()
    filters: list = field(default_factory=list)   # [(param, label, field_name, choices_callable(farm))]
    form_class: type | None = None
    detail_url: object = None      # callable(obj, farm) -> url
    initial: object = None         # callable(request) -> dict
    after_save: object = None      # callable(obj, request, created)
    per_page: int = 100
    app: str = ""
    extra_rows: object = None      # callable(request) -> [(cells, url)]: built-in rows shown after the stored ones

    def __post_init__(self):
        self.singular = self.singular or self.title.rstrip("s")
        self.add_role = self.add_role or self.edit_role
        self.shared = issubclass(self.model, CoreOrFarm)

    # ----------------------------------------------------------------- helpers
    def base(self, request):
        return f"{request.farm.base_url}{self.app}/{self.slug}/"

    def qs(self, request):
        qs = scoped_queryset(self.model, request.farm)
        return qs.order_by(*self.order_by) if self.order_by else qs

    def get_obj(self, request, pk):
        obj = self.qs(request).filter(pk=pk).first()
        if obj is None:
            raise Http404
        return obj

    def can_edit(self, request, obj=None):
        m = request.membership
        if obj is not None and self.shared and obj.farm_id is None:
            return request.user.can_curate()
        return bool(m and ROLE_RANK[m.role] >= ROLE_RANK[self.edit_role])

    def can_add_to_farm(self, request):
        m = request.membership
        return bool(m and ROLE_RANK[m.role] >= ROLE_RANK[self.add_role])

    def can_add(self, request):
        """Farm role allows adding, or a curator adding shared content straight to Core."""
        return self.can_add_to_farm(request) or (self.shared and self.slug in PUBLISH_KINDS
                                                 and request.user.can_curate())

    def make_form(self, request, instance=None):
        cls = self.form_class or forms.modelform_factory(self.model, form=FarmModelForm, fields=self.fields)
        initial = self.initial(request) if (self.initial and instance is None) else None
        return cls(request.POST or None, request.FILES or None, instance=instance, farm=request.farm, initial=initial)

    # ----------------------------------------------------------------- views
    def list_view(self, request, farm):
        qs = self.qs(request)
        q = request.GET.get("q", "").strip()
        if q and self.search_fields:
            cond = models.Q()
            for f in self.search_fields:
                cond |= models.Q(**{f"{f}__icontains": q})
            qs = qs.filter(cond)
        active_filters = []
        for param, label, fname, choices in self.filters:
            val = request.GET.get(param, "")
            if val:
                qs = qs.filter(**{fname: None if val == "none" else val})
            active_filters.append({"param": param, "label": label, "value": val,
                                   "choices": choices(request.farm)})
        if self.shared:
            scope = request.GET.get("scope", "")
            if scope == "core":
                qs = qs.filter(farm__isnull=True)
            elif scope == "farm":
                qs = qs.filter(farm=request.farm)
        page = Paginator(qs, self.per_page).get_page(request.GET.get("page"))
        rows = []
        for obj in page:
            cells = []
            for _, acc in self.columns:
                if callable(acc):
                    v = acc(obj)
                elif hasattr(obj, f"get_{acc}_display"):
                    v = getattr(obj, f"get_{acc}_display")()
                else:
                    v = getattr(obj, acc, "")
                    if callable(v):
                        v = v()
                cells.append("" if v is None else v)
            rows.append({"obj": obj, "cells": cells, "core": self.shared and obj.farm_id is None,
                         "url": self.detail_url(obj, request.farm) if self.detail_url else f"{self.base(request)}{obj.pk}/edit/"})
        if self.extra_rows and not q and page.number == 1:
            rows += [{"obj": None, "cells": cells, "core": False, "url": url} for cells, url in self.extra_rows(request)]
        return render(request, "core/crud_list.html", {
            "crud": self, "rows": rows, "page": page, "q": q, "filters": active_filters,
            "headers": [c[0] for c in self.columns], "base": self.base(request),
            "can_add": self.can_add(request), "scope": request.GET.get("scope", ""),
            "is_beds": self.slug == "beds" and self.model.__name__ == "Bed"})

    @method_decorator(transaction.atomic)
    def edit_view(self, request, farm, pk=None):
        obj = self.get_obj(request, pk) if pk else None
        if obj is None and not self.can_add(request):
            raise PermissionDenied
        if obj is not None and not self.can_edit(request, obj):
            if request.method == "POST":
                raise PermissionDenied
            readonly = True
        else:
            readonly = False
        form = self.make_form(request, obj)
        if request.method == "POST" and form.is_valid():
            new = form.save(commit=False)
            created = new.pk is None
            to_core = created and self.shared and request.POST.get("to_core") == "1" and request.user.can_curate()
            if created and not to_core and not self.can_add_to_farm(request):
                raise PermissionDenied  # a curator without a farm role here may only add to Core
            if created and hasattr(new, "farm_id"):
                new.farm = request.farm
            if self.shared and new.farm_id is None and not request.user.can_curate():
                raise PermissionDenied
            if self.shared and not created and new.farm_id is None:
                new.version = (new.version or 1) + 1
            new.save()
            form.save_m2m()
            if self.after_save:
                self.after_save(new, request, created)
            if to_core:
                from inputs.publishing import move_to_core
                new, extra = move_to_core(new)
                messages.success(request, f"{self.singular} saved to Core — every farm can now use it."
                                 + (f" Also published: {', '.join(map(str, extra))}." if extra else ""))
            else:
                messages.success(request, f"{self.singular} saved.")
            nxt = request.POST.get("next") or request.GET.get("next")
            if nxt and nxt.startswith("/"):
                return redirect(nxt)
            if self.detail_url:
                return redirect(self.detail_url(new, request.farm))
            return redirect(self.base(request))
        return render(request, "core/crud_form.html", {
            "crud": self, "form": form, "obj": obj, "base": self.base(request), "readonly": readonly,
            "is_core": bool(obj is not None and self.shared and obj.farm_id is None),
            "publish_kinds": PUBLISH_KINDS, "core_only": obj is None and not self.can_add_to_farm(request),
            "next": request.GET.get("next", "")})

    def delete_view(self, request, farm, pk):
        obj = self.get_obj(request, pk)
        if not self.can_edit(request, obj):
            raise PermissionDenied
        if request.method == "POST":
            try:
                obj.delete()
            except models.ProtectedError:
                messages.error(request, f"This {self.singular.lower()} is used by other records, so it can't be "
                                        "deleted. Remove those first.")
                return redirect(self.base(request))
            messages.success(request, f"{self.singular} deleted.")
            nxt = request.POST.get("next", "")
            return redirect(nxt if nxt.startswith("/") else self.base(request))
        return render(request, "core/confirm_delete.html", {"obj": obj, "what": self.singular,
                                                            "cancel": self.base(request),
                                                            "next": request.GET.get("next", "")})

    def urls(self):
        n = f"{self.app}_{self.slug}"
        return [
            path(f"{self.slug}/", self.list_view, name=f"{n}_list"),
            path(f"{self.slug}/new/", self.edit_view, name=f"{n}_new"),
            path(f"{self.slug}/<int:pk>/edit/", self.edit_view, name=f"{n}_edit"),
            path(f"{self.slug}/<int:pk>/delete/", self.delete_view, name=f"{n}_delete"),
        ]
