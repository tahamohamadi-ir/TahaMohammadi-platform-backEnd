from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0037_learning_sync"),
    ]

    operations = [
        migrations.AddField(
            model_name="course",
            name="content_repo",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Where the lesson text is maintained (repo/path); set by the repo sync.",
                max_length=300,
            ),
        ),
    ]
