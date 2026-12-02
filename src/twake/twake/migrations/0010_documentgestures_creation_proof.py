from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("twake", "0009_instances_as_hosts"),
    ]

    operations = [
        migrations.AddField(
            model_name="documentgestures",
            name="creation_proof",
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
    ]
