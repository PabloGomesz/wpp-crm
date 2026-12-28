from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Usuario


@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    list_display = ("username", "first_name", "papel", "is_active")
    list_filter = ("papel", "is_active")
    fieldsets = UserAdmin.fieldsets + (("CRM", {"fields": ("papel", "crm_id")}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("CRM", {"fields": ("papel", "crm_id")}),)
