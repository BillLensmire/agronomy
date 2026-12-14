from django.apps import AppConfig


class PlannerConfig(AppConfig):
    name = "planner"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.db.models.signals import post_delete, post_save

        from accounts.models import Farm
        from garden.models import Crop, Planting
        from inputs.models import RecipeBatch

        from . import services

        def planting_saved(sender, instance, **kw):
            services.sync_planting(instance)

        def batch_saved(sender, instance, **kw):
            services.sync_batch(instance)

        def source_deleted(sender, instance, **kw):
            from django.contrib.contenttypes.models import ContentType

            from .models import Task
            Task.objects.filter(source_type=ContentType.objects.get_for_model(sender), source_id=instance.pk,
                                completed=False).delete()

        def farm_saved(sender, instance, created, **kw):
            if created:
                from .models import ensure_defaults
                ensure_defaults(instance)

        from .models import FarmTemplate
        post_save.connect(farm_saved, sender=Farm, dispatch_uid="planner_farm_boards")
        post_delete.connect(source_deleted, sender=Crop, dispatch_uid="planner_crop_del")
        post_delete.connect(source_deleted, sender=FarmTemplate, dispatch_uid="planner_sub_del")
        post_save.connect(planting_saved, sender=Planting, dispatch_uid="planner_planting")
        post_save.connect(batch_saved, sender=RecipeBatch, dispatch_uid="planner_batch")
        post_delete.connect(source_deleted, sender=Planting, dispatch_uid="planner_planting_del")
        post_delete.connect(source_deleted, sender=RecipeBatch, dispatch_uid="planner_batch_del")
