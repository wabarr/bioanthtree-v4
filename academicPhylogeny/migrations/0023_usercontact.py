"""
Record the userContact model in migration state.

The model existed in models.py since 2017, but its CreateModel operation was
commented out of 0011/0012, so the production table was created outside the
migration history. This migration adds it to the state and creates the table
only when it does not already exist (fresh databases), so it is safe to run
against the existing production DB without --fake.
"""

from django.db import migrations, models


def create_usercontact_table_if_missing(apps, schema_editor):
    model = apps.get_model("academicPhylogeny", "userContact")
    table = model._meta.db_table
    existing = schema_editor.connection.introspection.table_names()
    if table not in existing:
        schema_editor.create_model(model)


class Migration(migrations.Migration):

    dependencies = [
        ("academicPhylogeny", "0022_auto_20180214_0923"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name="userContact",
                    fields=[
                        ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                        ("email", models.EmailField(max_length=254, verbose_name="Your Email Address")),
                        ("first_name", models.CharField(max_length=100, verbose_name="Your First Name")),
                        ("last_name", models.CharField(max_length=100, verbose_name="Your Last Name")),
                        ("affiliation", models.CharField(max_length=100, verbose_name="Your Institutional Affiliation")),
                        ("message", models.TextField(max_length=2000, verbose_name="Your message")),
                        ("dealt_with", models.BooleanField(default=False)),
                        ("admin_notes", models.TextField(max_length=1000)),
                        ("date_sent", models.DateTimeField(auto_now_add=True)),
                        ("date_last_modified", models.DateTimeField(auto_now=True)),
                    ],
                    options={
                        "ordering": ("dealt_with", "-date_sent"),
                    },
                ),
            ],
            database_operations=[],
        ),
        # runs after the state change above, so the historical model is available
        migrations.RunPython(create_usercontact_table_if_missing, migrations.RunPython.noop),
    ]
