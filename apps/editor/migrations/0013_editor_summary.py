"""Shorter summaries for installations still using the initial English prompt."""

from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

ORIGINAL = "Summarize changes, verification results and remaining issues in plain German."
SUMMARY = (
    "For finish, write one or two short sentences in German, at most 35 words. "
    "Name the affected page or pages and the concrete change. Include relevant new values. "
    "Do not list unchanged details, internal paths, tools, or routine checks. "
    "Do not ask for confirmation in the summary. If you still need information, call ask_user instead."
)


def update_default(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    versions = apps.get_model("editor", "PromptVersion").objects.using(
        schema_editor.connection.alias
    )
    global_prompts = versions.filter(domain=None, purpose="summarize_changes")
    if global_prompts.count() == 1 and global_prompts.filter(text=ORIGINAL, author=None).exists():
        versions.create(purpose="summarize_changes", text=SUMMARY)


class Migration(migrations.Migration):
    dependencies = [("editor", "0012_editreview_digest")]
    operations = [migrations.RunPython(update_default, migrations.RunPython.noop)]
