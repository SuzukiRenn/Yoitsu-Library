import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('booklist', '0022_account_nickname_confirmation')]

    operations = [
        migrations.CreateModel(
            name='Favorite',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('ranking_key', models.CharField(blank=True, default='', max_length=24)),
                ('account', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='booklist.account')),
                ('work', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, to='booklist.work')),
            ],
        ),
        migrations.AddConstraint('favorite', models.CheckConstraint(
            condition=(models.Q(ranking_key='', work__isnull=False) |
                (models.Q(work__isnull=True) & ~models.Q(ranking_key=''))),
            name='favorite_one_target')),
        migrations.AddConstraint('favorite', models.UniqueConstraint(
            fields=('account', 'work'), name='favorite_account_work')),
        migrations.AddConstraint('favorite', models.UniqueConstraint(
            condition=~models.Q(ranking_key=''), fields=('account', 'ranking_key'), name='favorite_account_ranking')),
    ]
