from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("twake", "0011_managedinvitation_previous_role"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="grantmember", name="twake_grant_member_unique_email"
        ),
        migrations.AlterField(
            model_name="grantmember",
            name="email",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddConstraint(
            model_name="grantmember",
            constraint=models.UniqueConstraint(
                fields=("grant", "email", "workplace_fqdn"),
                name="twake_grant_member_unique_identity",
            ),
        ),
    ]
