from django.urls import path
from .views_tables import tables_page, table_add_record, table_edit_record, table_delete_record
from .views_tables import table_row_display, table_row_edit, table_row_save
from .views_graphs import graphs_page, graphs_data
from .views_diabetes import diabetes_risk_form
from .views import dashboard, diabetes_risk_create, analytics_page, dashboard_data, automation_page
from .views import outlook_connect, outlook_callback, outlook_disconnect, automation_run_once
from .views import automation_save, automation_delete, automation_upload_lookup
from .views_search import global_search, person_activity
urlpatterns = [
    path("tables/", tables_page, name="tables_page"),
    path("tables/<str:table_key>/add/", table_add_record, name="table_add_record"),
    path("tables/<str:table_key>/<int:pk>/edit/", table_edit_record, name="table_edit_record"),
    path("tables/<str:table_key>/<int:pk>/delete/", table_delete_record, name="table_delete_record"),
    path("tables/<str:table_key>/<int:pk>/row/", table_row_display, name="table_row_display"),
    path("tables/<str:table_key>/<int:pk>/row/edit/", table_row_edit, name="table_row_edit"),
    path("tables/<str:table_key>/<int:pk>/row/save/", table_row_save, name="table_row_save"),
    path("graphs/", graphs_page, name="graphs_page"),
    path("graphs/data/", graphs_data, name="graphs_data"),
    path("analytics/", analytics_page, name="analytics_page"),
    path("automation/", automation_page, name="automation_page"),
    path("automation/outlook/connect/", outlook_connect, name="outlook_connect"),
    path("automation/outlook/callback/", outlook_callback, name="outlook_callback"),
    path("automation/outlook/disconnect/", outlook_disconnect, name="outlook_disconnect"),
    path("automation/run-once/", automation_run_once, name="automation_run_once"),
    path("automation/lookup/upload/", automation_upload_lookup, name="automation_upload_lookup"),
    path("automation/save/", automation_save, name="automation_save"),
    path("automation/<int:workflow_id>/delete/", automation_delete, name="automation_delete"),
    path("dashboard/data/", dashboard_data, name="dashboard_data"),
    path("forms/<int:pk>/diabetes-risk/", diabetes_risk_form, name="diabetes_risk_form"),
    path("", dashboard, name="dashboard"),
    path("diabetes/new/", diabetes_risk_create, name="diabetes_risk_create"),
    path("search/", global_search, name="global_search"),
    path("search/person/", person_activity, name="person_activity"),
]
