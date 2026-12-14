from django.urls import path

from . import spray_views, views

urlpatterns = [
    path("", views.inputs_home, name="inputs"),
    path("recipes/", views.recipe_list, name="recipe_list"),
    path("recipes/new/", views.recipe_edit, name="recipe_new"),
    path("recipes/<int:pk>/", views.recipe_detail, name="recipe_detail"),
    path("recipes/<int:pk>/edit/", views.recipe_edit, name="recipe_edit"),
    path("recipes/<int:pk>/delete/", views.recipe_delete, name="recipe_delete"),
    path("batches/<int:pk>/", views.batch_detail, name="batch_detail"),
    path("tank-mixes/", views.tank_mix_list, name="tank_mix_list"),
    path("tank-mixes/new/", views.tank_mix_edit, name="tank_mix_new"),
    path("tank-mixes/<int:pk>/", views.tank_mix_detail, name="tank_mix_detail"),
    path("tank-mixes/<int:pk>/edit/", views.tank_mix_edit, name="tank_mix_edit"),
    path("tank-mixes/<int:pk>/delete/", views.tank_mix_delete, name="tank_mix_delete"),
    path("purchases/", views.purchase_list, name="purchase_list"),
    path("purchases/new/", views.purchase_edit, name="purchase_new"),
    path("purchases/<int:pk>/edit/", views.purchase_edit, name="purchase_edit"),
    path("purchases/<int:pk>/delete/", views.purchase_delete, name="purchase_delete"),
    path("purchases/<int:pk>/receive/", spray_views.purchase_receive, name="purchase_receive"),
    path("spray-programs/", spray_views.program_list, name="spray_program_list"),
    path("spray-programs/new/", spray_views.program_edit, name="spray_program_new"),
    path("spray-programs/<int:pk>/", spray_views.program_detail, name="spray_program_detail"),
    path("spray-programs/<int:pk>/edit/", spray_views.program_edit, name="spray_program_edit"),
    path("spray-programs/<int:pk>/delete/", spray_views.program_delete, name="spray_program_delete"),
    path("sprays/<int:pk>/", spray_views.event_detail, name="spray_event"),
    path("sprays/<int:pk>/record/", spray_views.event_record, name="spray_event_record"),
    path("sprays/<int:pk>/skip/", spray_views.event_skip, name="spray_event_skip"),
    path("sprays/<int:pk>/reopen/", spray_views.event_reopen, name="spray_event_reopen"),
    path("sprays/<int:pk>/move/", spray_views.event_move, name="spray_event_move"),
    path("spray-needs/", spray_views.needs, name="spray_needs"),
]
for crud in views.CRUDS.values():
    urlpatterns += crud.urls()
