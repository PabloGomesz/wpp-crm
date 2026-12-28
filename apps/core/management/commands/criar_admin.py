import os

from django.core.management.base import BaseCommand

from apps.core.models import Usuario


class Command(BaseCommand):
    help = "Cria o primeiro administrador com ADMIN_USUARIO e ADMIN_SENHA. Se já existir algum, não faz nada."

    def handle(self, *args, **opcoes):
        nome, senha = os.getenv("ADMIN_USUARIO", ""), os.getenv("ADMIN_SENHA", "")
        if not nome or Usuario.objects.filter(is_superuser=True).exists():
            return
        if len(senha) < 12:
            self.stderr.write("Administrador não criado: ADMIN_SENHA precisa de pelo menos 12 caracteres.")
            return
        Usuario.objects.create_superuser(nome, password=senha)
        self.stdout.write(f"Administrador {nome} criado.")
