from django.conf import settings
from django.db import migrations, models


def copiar_atendente(apps, schema_editor):
    """Cada número antigo fica liberado para quem o conectou e ganha o nome dessa pessoa."""
    Canal = apps.get_model("canais", "Canal")
    for canal in Canal.objects.select_related("atendente"):
        canal.acessos.add(canal.atendente_id)
        # Modelo histórico: sem os métodos do Usuario, então o nome é montado aqui.
        a = canal.atendente
        canal.nome = (f"{a.first_name} {a.last_name}".strip() or a.username)[:80]
        canal.save(update_fields=["nome"])


def voltar(apps, schema_editor):
    raise RuntimeError("Não dá para voltar: um número pode estar liberado para várias pessoas.")


class Migration(migrations.Migration):
    dependencies = [
        ("canais", "0003_verificacao"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(model_name="canal", name="nome", field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name="canal", name="arquivado", field=models.BooleanField(default=False)),
        migrations.AddField(
            model_name="canal",
            name="acessos",
            field=models.ManyToManyField(blank=True, related_name="canais", to=settings.AUTH_USER_MODEL),
        ),
        migrations.RunPython(copiar_atendente, voltar),
        migrations.RemoveField(model_name="canal", name="atendente"),
    ]
