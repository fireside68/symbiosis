"""
Wipe the demo back to its seeded state: every event, raw alert, device and
audit row goes, then seed_demo runs again. Tenants and users are kept.

The audit log is append-only at the database (migrations 0003 and 0005), so
the app itself cannot delete those rows. Resetting has to drop the triggers,
delete, and put the triggers back, all in one transaction. That's the honest
limit of a trigger: it stops the application, not someone with schema
rights. This command is that someone, on purpose, and only for the demo.

Usage: python manage.py reset_demo
"""
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from events.models import AnalystAction, Device, Event
from ingest.models import RawAlert

TRIGGERS = {
    "sqlite": {
        "drop": [
            "DROP TRIGGER IF EXISTS analyst_action_no_update",
            "DROP TRIGGER IF EXISTS analyst_action_no_delete",
        ],
        "module": "events.migrations.0005_append_only_trigger_sqlite",
    },
    "postgresql": {
        "drop": ["DROP TRIGGER IF EXISTS analyst_action_append_only ON events_analystaction"],
        "module": "events.migrations.0003_append_only_trigger",
    },
}


class Command(BaseCommand):
    help = "Reset demo data to the seeded state (drops and restores the audit triggers)."

    def handle(self, *args, **options):
        from importlib import import_module

        spec = TRIGGERS.get(connection.vendor)
        if spec is None:
            self.stderr.write(f"Unsupported database: {connection.vendor}")
            return
        trigger_sql = import_module(spec["module"]).TRIGGER_SQL
        if isinstance(trigger_sql, str):
            trigger_sql = [trigger_sql]

        with transaction.atomic(), connection.cursor() as cursor:
            for sql in spec["drop"]:
                cursor.execute(sql)
            counts = {
                "audit rows": AnalystAction.objects.all().delete()[0],
                "events": Event.objects.all().delete()[0],
                "raw alerts": RawAlert.objects.all().delete()[0],
                "devices": Device.objects.all().delete()[0],
            }
            for sql in trigger_sql:
                cursor.execute(sql)

        self.stdout.write("Deleted " + ", ".join(f"{n} {k}" for k, n in counts.items()))
        call_command("seed_demo", stdout=self.stdout)
