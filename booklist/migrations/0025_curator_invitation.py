import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('booklist', '0024_book_help_reply_likes'),
    ]

    operations = [
        migrations.CreateModel(
            name='CuratorInvitation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('role', models.CharField(choices=[('member', '成员'), ('editor', '策展者')], max_length=10)),
                ('recipient', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='booklist.account')),
                ('shelf', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='invitations', to='booklist.curatedshelf')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('shelf', 'recipient'), name='course_invitation_unique')],
            },
        ),
    ]
