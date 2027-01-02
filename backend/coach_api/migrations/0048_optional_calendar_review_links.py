"""Allow ordinary bookings without changing existing review associations."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('coach_api', '0047_merge_dev_and_main')]
    operations = [
        migrations.AlterField(
            model_name='coachcalendarevent', name='review_template_id',
            field=models.CharField(max_length=128, blank=True, null=True),
        ),
        migrations.AlterField(
            model_name='coachcalendarevent', name='review_instance_id',
            field=models.CharField(max_length=128, blank=True, null=True),
        ),
    ]
