from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("twake", "0012_grantmember_identity"),
    ]

    operations = [
        migrations.CreateModel(
            name="EmailChange",
            fields=[
                (
                    "previous_email",
                    models.CharField(max_length=255, primary_key=True, serialize=False),
                ),
                ("email", models.CharField(max_length=255)),
                ("at", models.DateTimeField()),
            ],
            options={
                "db_table": "twake_email_change",
            },
        ),
    ]
