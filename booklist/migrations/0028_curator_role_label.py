from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('booklist', '0027_public_recommendation_sources')]

    operations = [
        migrations.AlterField(
            model_name='curator',
            name='role',
            field=models.CharField(choices=[('member', '成员'), ('editor', '书单编辑')], max_length=10),
        ),
        migrations.AlterField(
            model_name='curatorinvitation',
            name='role',
            field=models.CharField(choices=[('member', '成员'), ('editor', '书单编辑')], max_length=10),
        ),
    ]
