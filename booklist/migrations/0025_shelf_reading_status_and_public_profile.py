from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('booklist', '0024_public_recommendation_sources')]

    operations = [
        migrations.AddField(
            model_name='account',
            name='public_profile',
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddField(
            model_name='account',
            name='public_shelf',
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.RemoveConstraint(
            model_name='favorite',
            name='favorite_one_target',
        ),
        migrations.AddField(
            model_name='favorite',
            name='custom_author',
            field=models.CharField(blank=True, db_default='', default='', max_length=80),
        ),
        migrations.AddField(
            model_name='favorite',
            name='custom_title',
            field=models.CharField(blank=True, db_default='', default='', max_length=120),
        ),
        migrations.AddField(
            model_name='favorite',
            name='custom_cover',
            field=models.CharField(blank=True, db_default='', default='', max_length=40),
        ),
        migrations.AddField(
            model_name='favorite',
            name='status',
            field=models.CharField(choices=[('want', '待读'), ('reading', '在读'), ('done', '读完')], db_default='want', default='want', max_length=10),
        ),
        migrations.AddField(
            model_name='favorite',
            name='status_updated_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='favorite',
            name='position',
            field=models.PositiveIntegerField(db_default=0, default=0),
        ),
        migrations.AddConstraint(
            model_name='favorite',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(custom_author='', custom_cover='', custom_title='', ranking_key='', work__isnull=False) |
                    (models.Q(custom_author='', custom_cover='', custom_title='', work__isnull=True) & ~models.Q(ranking_key='')) |
                    (models.Q(ranking_key='', work__isnull=True) & ~models.Q(custom_title=''))
                ),
                name='favorite_one_target',
            ),
        ),
        migrations.AddConstraint(
            model_name='favorite',
            constraint=models.CheckConstraint(
                condition=models.Q(status__in=['want', 'reading', 'done']),
                name='favorite_status',
            ),
        ),
    ]
