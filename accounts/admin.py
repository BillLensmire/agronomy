from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import Farm, Invitation, InvitationEvent, Membership, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ["email"]
    list_display = ["email", "display_name", "is_core_curator", "is_superuser", "is_active"]
    list_filter = ["is_core_curator", "is_superuser", "is_active"]
    search_fields = ["email", "display_name"]
    fieldsets = (
        (None, {"fields": ("email", "password", "display_name")}),
        ("Roles", {"fields": ("is_active", "is_core_curator", "is_staff", "is_superuser")}),
    )
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("email", "password1", "password2")}),)


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0


@admin.register(Farm)
class FarmAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "zip_code", "hardiness_zone"]
    inlines = [MembershipInline]
    exclude = ["anthropic_key_enc"]


class InvitationEventInline(admin.TabularInline):
    model = InvitationEvent
    extra = 0
    readonly_fields = ["at", "action", "by", "detail"]
    can_delete = False


@admin.register(Invitation)
class InvitationAdmin(admin.ModelAdmin):
    list_display = ["email", "farm", "role", "status_label", "send_count", "last_sent_at", "expires"]
    list_filter = ["farm", "role"]
    search_fields = ["email"]
    exclude = ["token"]
    inlines = [InvitationEventInline]
