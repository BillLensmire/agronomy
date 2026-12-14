from django.contrib import admin

from .models import AIUsage, ChatSession, LabInterpretation, PhotoDiagnosis, Proposal


@admin.register(AIUsage)
class AIUsageAdmin(admin.ModelAdmin):
    list_display = ("created", "farm", "user", "feature", "model", "input_tokens", "output_tokens", "cost_usd", "ok")
    list_filter = ("feature", "ok", "farm")


@admin.register(ChatSession)
class ChatSessionAdmin(admin.ModelAdmin):
    list_display = ("title", "farm", "owner", "shared", "updated")
    list_filter = ("farm",)


@admin.register(Proposal)
class ProposalAdmin(admin.ModelAdmin):
    list_display = ("title", "farm", "source", "status", "run_status", "created")
    list_filter = ("source", "status", "farm")


admin.site.register(LabInterpretation)
admin.site.register(PhotoDiagnosis)
