from django.contrib import admin

from .models import Canal


@admin.register(Canal)
class CanalAdmin(admin.ModelAdmin):
    list_display = ("nome", "telefone", "status", "arquivado", "caiu_em", "verificado_em")
    list_filter = ("arquivado", "status")
    filter_horizontal = ("acessos",)
    readonly_fields = ("sessao_id", "status", "telefone", "ultimo_erro", "monitorar", "caiu_em", "verificado_em")
