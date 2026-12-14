from django.contrib import admin

from .models import Claim, ClaimLink, ClaimSource, ExtractionRun


class SourceInline(admin.TabularInline):
    model = ClaimSource
    extra = 0
    raw_id_fields = ("item",)


@admin.register(Claim)
class ClaimAdmin(admin.ModelAdmin):
    list_display = ("statement", "topic", "confidence", "status", "farm", "updated")
    list_filter = ("status", "topic", "confidence", "farm")
    search_fields = ("statement", "mechanism")
    inlines = [SourceInline]


@admin.register(ExtractionRun)
class ExtractionRunAdmin(admin.ModelAdmin):
    list_display = ("item", "farm", "status", "claims_found", "created")


admin.site.register(ClaimLink)
