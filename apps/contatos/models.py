from django.db import models


class Contato(models.Model):
    class Origem(models.IntegerChoices):
        """De onde veio o nome. O número maior vence."""

        PERFIL = 1, "Perfil do WhatsApp"
        AGENDA = 2, "Agenda do celular"
        MANUAL = 3, "Digitado no CRM"

    nome = models.CharField(max_length=255, blank=True)
    nome_origem = models.PositiveSmallIntegerField(choices=Origem.choices, default=Origem.PERFIL)
    foto = models.FileField(upload_to="contatos/", blank=True)
    # Quando a foto e o nome foram buscados no WhatsApp pela última vez.
    perfil_em = models.DateTimeField(null=True, blank=True)
    telefone = models.CharField(max_length=20, unique=True, null=True, blank=True)
    # ID oculto que o WhatsApp pode usar no lugar do telefone (termina em @lid).
    lid = models.CharField(max_length=64, unique=True, null=True, blank=True)
    crm_lead_id = models.CharField("ID do lead no CRM (PHP)", max_length=64, blank=True, db_index=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.nome or self.telefone or self.lid or f"Contato {self.pk}"

    def dar_nome(self, nome, origem):
        """Troca o nome se a origem valer tanto quanto a atual. Devolve se mudou; não grava."""
        nome = (nome or "").strip()[:255]
        if not nome or (self.nome and origem < self.nome_origem):
            return False
        mudou = (nome, origem) != (self.nome, self.nome_origem)
        self.nome, self.nome_origem = nome, origem
        return mudou

    @property
    def chat_id(self):
        return f"{self.telefone}@c.us" if self.telefone else self.lid
