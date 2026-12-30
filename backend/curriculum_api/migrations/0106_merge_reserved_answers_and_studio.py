"""Join the independent review-answer repair and Studio storage migrations."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('curriculum_api', '0104_studio_week_points'),
        ('curriculum_api', '0105_reserved_review_answer_fields'),
    ]
    operations = []
