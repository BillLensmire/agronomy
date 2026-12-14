from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Read-only: the audit trail must not be editable from the UI (STANDARD.md D.1)."""
    list_display = ["timestamp", "user_email", "action", "model", "object_repr", "farm_id", "ip"]
    list_filter = ["action", "model"]
    search_fields = ["user_email", "object_repr", "detail"]
    date_hierarchy = "timestamp"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
