from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('qms_api', '0008_hubanalysis')]
    operations = [
        migrations.CreateModel(
            name='HubMaterial',
            fields=[
                ('fingerprint', models.CharField(max_length=64, primary_key=True, serialize=False)),
                ('programme', models.CharField(max_length=255)),
                ('module', models.CharField(max_length=128)),
                ('week', models.CharField(max_length=128)),
                ('component', models.CharField(max_length=128)),
                ('topic', models.CharField(max_length=8, blank=True)),
                ('kind', models.CharField(max_length=32)),
                ('content', models.JSONField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={'db_table': 'qms_hub_material'},
        ),
    ]
