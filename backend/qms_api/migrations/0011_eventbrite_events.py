import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('qms_api', '0010_hublearnerexclusion'),
    ]

    operations = [
        migrations.CreateModel(
            name='HubEventbriteEvent',
            fields=[
                ('event_id', models.CharField(max_length=64, primary_key=True, serialize=False)),
                ('organization_id', models.CharField(db_index=True, max_length=64)),
                ('title', models.TextField()),
                ('starts_at', models.DateTimeField(db_index=True)),
                ('ends_at', models.DateTimeField()),
                ('status', models.CharField(max_length=64)),
                ('synced_at', models.DateTimeField()),
            ],
            options={
                'db_table': 'qms_hub_eventbrite_event',
            },
        ),
        migrations.CreateModel(
            name='HubEventbriteRegistration',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('attendee_id', models.CharField(max_length=64)),
                ('name', models.TextField(blank=True)),
                ('email', models.TextField(blank=True)),
                ('status', models.CharField(blank=True, max_length=64)),
                ('checked_in', models.BooleanField(null=True)),
                ('cancelled', models.BooleanField(null=True)),
                ('refunded', models.BooleanField(null=True)),
                ('last_seen_at', models.DateTimeField()),
                ('event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='registrations', to='qms_api.hubeventbriteevent')),
            ],
            options={
                'db_table': 'qms_hub_eventbrite_registration',
                'constraints': [models.UniqueConstraint(fields=('event', 'attendee_id'), name='qms_eventbrite_ticket_unique')],
            },
        ),
    ]
