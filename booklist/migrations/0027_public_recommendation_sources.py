from datetime import timedelta
from importlib import import_module

import django.db.models.deletion
from django.db import migrations, models


def backfill(apps, schema_editor):
    alias = schema_editor.connection.alias
    public = apps.get_model('booklist', 'PublicRecommendation').objects.using(alias)
    sources = apps.get_model('booklist', 'Recommendation').objects.using(alias)
    active = dict(archived_at__isnull=True, invalidated_at__isnull=True, withdrawn_at__isnull=True)
    candidates = sources.filter(**active, scope='activity', activity__sync_public=True,
        activity_work__archived_at__isnull=True, activity_work__merged_into__isnull=True)
    for row in public.filter(**active).iterator():
        identity = dict(work_id=row.work_id, anonymous_client_id=row.anonymous_client_id)
        # The historical write created the activity row just before the public row.
        # A prior public cancellation cuts off that generation even if the activity is still valid.
        start = row.created_at - timedelta(seconds=2) if row.origin == 'activity' else row.created_at
        previous = public.filter(**identity, withdrawn_at__lte=row.created_at).order_by('-withdrawn_at').first()
        linked = candidates.filter(**identity, created_at__gte=start)
        if previous:
            linked = linked.filter(created_at__gt=previous.withdrawn_at)
        if linked.update(public_source_id=row.pk) and row.origin == 'activity':
            public.filter(pk=row.pk).update(standalone=False)
        # With no provable live link, keep the historic public membership explicitly cancellable.


def restore_recommendation_triggers(apps, schema_editor):
    # Reversing the nullable foreign key can rebuild the recommendation table on SQLite.
    statements = import_module('booklist.migrations.0002_integrity').statements
    for statement in statements():
        if statement.startswith(('CREATE TRIGGER track_recommendation_', 'CREATE TRIGGER scope_recommendation_',
                                 'CREATE TRIGGER snapshot_references ')):
            schema_editor.execute(statement.replace('CREATE TRIGGER ', 'CREATE TRIGGER IF NOT EXISTS ', 1))


def unlink_schema_before_reverse(apps, schema_editor):
    schema_editor.execute('DROP TRIGGER IF EXISTS snapshot_references')


class Migration(migrations.Migration):
    dependencies = [('booklist', '0026_private_favorites')]

    operations = [
        migrations.RunPython(migrations.RunPython.noop, restore_recommendation_triggers),
        migrations.RunSQL(
            'ALTER TABLE booklist_publicrecommendation ADD COLUMN standalone bool NOT NULL DEFAULT 1',
            'ALTER TABLE booklist_publicrecommendation DROP COLUMN standalone',
            state_operations=[migrations.AddField(model_name='publicrecommendation', name='standalone',
                field=models.BooleanField(default=True, db_default=True))],
        ),
        migrations.AddField(model_name='recommendation', name='public_source',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='activity_sources', to='booklist.publicrecommendation')),
        migrations.RunPython(backfill, unlink_schema_before_reverse),
    ]
