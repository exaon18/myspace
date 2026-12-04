from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0004_myuser_refferd'),
    ]

    operations = [
        migrations.AlterField(
            model_name='myuser',
            name='tgID',
            field=models.IntegerField(blank=True, null=True, unique=True),
        ),
        migrations.AddField(
            model_name='myuser',
            name='piID',
            field=models.CharField(blank=True, max_length=150, null=True, unique=True),
        ),
    ]