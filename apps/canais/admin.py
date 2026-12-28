from django.contrib import admin

from .models import Canal


@admin.register(Canal)
class CanalAdmin(admin.ModelAdmin):
    list_display = ("atendente", "telefone", "status", "caiu_em", "verificado_em")
    readonly_fields = ("sessao_id", "status", "telefone", "ultimo_erro", "monitorar", "caiu_em", "verificado_em")
