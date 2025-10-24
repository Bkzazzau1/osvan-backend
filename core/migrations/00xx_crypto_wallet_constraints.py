from django.db import migrations, models


class Migration(migrations.Migration):
    # Keep 00xx right after initial so later 0002..0005 still apply, then 0006 merges.
    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        # Uniqueness: one wallet per (user, ticker, network)
        migrations.AlterUniqueTogether(
            name="cryptowallet",
            unique_together={("user", "ticker", "network")},
        ),
        # Helpful index for common lookups (user, network)
        migrations.AddIndex(
            model_name="cryptowallet",
            index=models.Index(
                fields=["user", "network"],
                name="idx_wallet_user_net",
            ),
        ),
    ]
