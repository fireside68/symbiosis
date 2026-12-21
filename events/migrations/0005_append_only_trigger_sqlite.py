"""SQLite twin of 0003. The live demo runs on SQLite, and the audit log
should be just as tamper-proof there. SQLite has no trigger functions, so
it takes one trigger per operation, each aborting the statement."""

from django.db import migrations

TRIGGER_SQL = [
    """
    CREATE TRIGGER IF NOT EXISTS analyst_action_no_update
    BEFORE UPDATE ON events_analystaction
    BEGIN
      SELECT RAISE(ABORT, 'analyst_action is append-only and cannot be modified');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS analyst_action_no_delete
    BEFORE DELETE ON events_analystaction
    BEGIN
      SELECT RAISE(ABORT, 'analyst_action is append-only and cannot be modified');
    END;
    """,
]

DROP_SQL = [
    "DROP TRIGGER IF EXISTS analyst_action_no_update;",
    "DROP TRIGGER IF EXISTS analyst_action_no_delete;",
]


def apply_trigger(apps, schema_editor):
    if schema_editor.connection.vendor == "sqlite":
        for sql in TRIGGER_SQL:
            schema_editor.execute(sql)


def drop_trigger(apps, schema_editor):
    if schema_editor.connection.vendor == "sqlite":
        for sql in DROP_SQL:
            schema_editor.execute(sql)


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0004_membership"),
    ]

    operations = [migrations.RunPython(apply_trigger, drop_trigger)]
