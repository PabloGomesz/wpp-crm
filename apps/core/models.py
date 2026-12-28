from django.contrib.auth.models import AbstractUser
from django.db import models


class Usuario(AbstractUser):
    class Papel(models.TextChoices):
        ATENDENTE = "atendente", "Atendente"
        GESTOR = "gestor", "Gestor"

    papel = models.CharField(max_length=20, choices=Papel.choices, default=Papel.ATENDENTE)
    crm_id = models.CharField(
        "ID no CRM (PHP)", max_length=64, unique=True, null=True, blank=True
    )

    @property
    def nome(self):
        return self.get_full_name() or self.username

    @property
    def eh_gestor(self):
        return self.is_superuser or self.papel == self.Papel.GESTOR

    def save(self, *args, **kwargs):
        self.crm_id = self.crm_id or None
        super().save(*args, **kwargs)
