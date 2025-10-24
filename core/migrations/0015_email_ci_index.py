from django.db import migrations

class Migration(migrations.Migration):
    # keep the dependency pointing at your latest core migration
    dependencies = [
        ("core", "0014_remove_userprofile_daily_limit_and_more"),
    ]

    operations = [
        migrations.RunSQL(
            sql="""
                CREATE UNIQUE INDEX IF NOT EXISTS auth_user_email_lower_uniq
                ON auth_user (lower(email));
            """,
            reverse_sql="""
                DROP INDEX IF EXISTS auth_user_email_lower_uniq;
            """,
        ),
    ]
