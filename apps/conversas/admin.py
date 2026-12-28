from django.contrib import admin

from .models import Conversa


@admin.register(Conversa)
class ConversaAdmin(admin.ModelAdmin):
    list_display = ("contato", "canal", "dono", "nao_lidas", "arquivada", "ultima_mensagem_em")
    list_filter = ("arquivada", "dono")
