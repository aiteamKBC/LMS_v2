"""Join the feedback type branch without changing either parent's operations."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('engagement_api', '0019_feedback_yes_no_link'),
        ('engagement_api', '0019_merge_feedback_branches'),
    ]

    operations = []
