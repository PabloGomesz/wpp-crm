from django.contrib import admin

from .models import Contato


@admin.register(Contato)
class ContatoAdmin(admin.ModelAdmin):
    list_display = ("nome", "telefone", "crm_lead_id")
    search_fields = ("nome", "telefone")
    exclude = ("foto", "perfil_em", "nome_origem")

    def save_model(self, request, obj, form, change):
        if "nome" in form.changed_data:
            # Nome digitado aqui vale mais que o do WhatsApp; se for apagado, busca de novo.
            obj.nome_origem = Contato.Origem.MANUAL if obj.nome else Contato.Origem.PERFIL
            obj.perfil_em = obj.perfil_em if obj.nome else None
        super().save_model(request, obj, form, change)
