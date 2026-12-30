from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("twake", "0010_documentgestures_creation_proof"),
    ]

    operations = [
        migrations.AddField(
            model_name="managedinvitation",
            name="previous_role",
            field=models.CharField(
                blank=True,
                choices=[
                    ("reader", "Reader"),
                    ("commenter", "Commenter"),
                    ("editor", "Editor"),
                    ("administrator", "Administrator"),
                    ("owner", "Owner"),
                ],
                db_default="",
                max_length=20,
            ),
        ),
    ]
