"""
Tests for what the public demo adds: the ingest API key, the SQLite twin of
the append-only trigger, reset_demo, and the alert simulator.
"""
import io
import json
from datetime import datetime, timezone
from unittest import skipUnless
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.utils import DatabaseError
from django.test import TestCase, override_settings

from events.management.commands import simulate_alerts
from events.models import AnalystAction, Device, Event, Tenant
from ingest.models import RawAlert

User = get_user_model()


def quiet():
    return io.StringIO()


class IngestApiKeyTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Acme")
        self.body = json.dumps(
            {"tenant_id": self.tenant.id, "source_id": "ids-01",
             "source_type": "ids", "payload": {"message": "scan"}}
        )

    def post(self, **headers):
        return self.client.post(
            "/ingest/", data=self.body, content_type="application/json", headers=headers
        )

    @override_settings(INGEST_API_KEY="s3cret")
    def test_missing_key_is_rejected(self):
        resp = self.post()
        self.assertEqual(resp.status_code, 401)
        self.assertFalse(RawAlert.objects.exists())

    @override_settings(INGEST_API_KEY="s3cret")
    def test_wrong_key_is_rejected(self):
        self.assertEqual(self.post(**{"X-Api-Key": "guess"}).status_code, 401)
        self.assertFalse(RawAlert.objects.exists())

    @override_settings(INGEST_API_KEY="s3cret")
    def test_right_key_is_accepted(self):
        self.assertEqual(self.post(**{"X-Api-Key": "s3cret"}).status_code, 202)

    @override_settings(INGEST_API_KEY="")
    def test_no_key_configured_means_open(self):
        self.assertEqual(self.post().status_code, 202)


class AuditFixtureMixin:
    def make_action(self):
        tenant, _ = Tenant.objects.get_or_create(name="Acme Robotics")
        user, _ = User.objects.get_or_create(username="auditor")
        device = Device.objects.create(
            tenant=tenant, kind=Device.Kind.IDS, name="ids-x", current_location="lab"
        )
        raw = RawAlert.objects.create(tenant=tenant, source_id="ids-x", source_type="ids", payload={})
        event = Event.objects.create(
            tenant=tenant, occurred_at=datetime.now(timezone.utc), severity="high",
            device=device, location="lab", summary="x", raw_alert=raw,
        )
        return AnalystAction.objects.create(
            analyst=user, event=event, action=AnalystAction.Action.CLAIM,
            from_status="open", to_status="in_progress",
        )

    def assert_append_only(self, action):
        # Postgres raises a generic DatabaseError from the trigger, SQLite an
        # IntegrityError (a subclass); either way the row must survive.
        with self.assertRaises(DatabaseError), transaction.atomic():
            AnalystAction.objects.filter(id=action.id).update(to_status="resolved")
        with self.assertRaises(DatabaseError), transaction.atomic():
            AnalystAction.objects.filter(id=action.id).delete()
        action.refresh_from_db()
        self.assertEqual(action.to_status, "in_progress")


@skipUnless(connection.vendor == "sqlite", "SQLite twin of the Postgres trigger")
class SqliteAppendOnlyTriggerTests(AuditFixtureMixin, TestCase):
    def test_update_and_delete_are_refused(self):
        action = self.make_action()
        with self.assertRaises(IntegrityError), transaction.atomic():
            AnalystAction.objects.filter(id=action.id).delete()
        self.assert_append_only(action)


class ResetDemoTests(AuditFixtureMixin, TestCase):
    def test_reset_wipes_activity_and_reseeds(self):
        call_command("seed_demo", stdout=quiet())
        self.make_action()
        self.assertEqual(AnalystAction.objects.count(), 1)

        with self.captureOnCommitCallbacks(execute=True):
            call_command("reset_demo", stdout=quiet())

        self.assertEqual(AnalystAction.objects.count(), 0)
        self.assertEqual(Event.objects.count(), 5)  # seed_demo's sample alerts, fresh
        self.assertTrue(User.objects.filter(username="analyst").exists())

    def test_triggers_are_restored_after_reset(self):
        call_command("reset_demo", stdout=quiet())
        self.assert_append_only(self.make_action())

    def test_seed_does_not_duplicate_sample_alerts(self):
        with self.captureOnCommitCallbacks(execute=True):
            call_command("seed_demo", stdout=quiet())
        with self.captureOnCommitCallbacks(execute=True):
            call_command("seed_demo", stdout=quiet())
        self.assertEqual(Event.objects.count(), 5)

    def test_unsupported_database_is_refused(self):
        err = io.StringIO()
        with patch.object(connection, "vendor", "oracle"):
            call_command("reset_demo", stdout=quiet(), stderr=err)
        self.assertIn("Unsupported database", err.getvalue())


class FakeResponse:
    status = 202

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class StopLoop(Exception):
    pass


class SimulateAlertsTests(TestCase):
    def setUp(self):
        self.acme = Tenant.objects.create(name="Acme Robotics")
        self.globex = Tenant.objects.create(name="Globex Industrial")
        self.cmd = simulate_alerts.Command(stdout=quiet(), stderr=quiet())

    @override_settings(INGEST_API_KEY="k123")
    def test_send_one_posts_a_real_ingest_request(self):
        with patch.object(simulate_alerts.urllib.request, "urlopen", return_value=FakeResponse()) as urlopen:
            self.cmd.send_one("http://localhost:8080/ingest/")

        req = urlopen.call_args.args[0]
        self.assertEqual(req.full_url, "http://localhost:8080/ingest/")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("X-api-key"), "k123")
        body = json.loads(req.data)
        self.assertIn(body["tenant_id"], {self.acme.id, self.globex.id})
        self.assertIn(body["payload"]["severity"], {"low", "medium", "high", "critical"})
        self.assertNotIn("{n}", body["payload"]["message"])

    def test_send_one_waits_for_seed_data(self):
        Tenant.objects.all().delete()
        with patch.object(simulate_alerts.urllib.request, "urlopen") as urlopen:
            self.cmd.send_one("http://localhost:8080/ingest/")
        urlopen.assert_not_called()

    def run_loop(self, days, reset_hour=9, send_side_effect=None):
        """Drive handle() through len(days) iterations, one fake 'now' each."""
        sleeps = [None] * len(days) + [StopLoop()]
        fake_dt = MagicMock(wraps=datetime)
        fake_dt.now.side_effect = [days[0]] + list(days)
        with patch.object(simulate_alerts.time, "sleep", side_effect=sleeps), \
                patch.object(simulate_alerts, "datetime", fake_dt), \
                patch.object(self.cmd, "send_one", side_effect=send_side_effect) as send, \
                patch.object(simulate_alerts, "call_command") as call:
            with self.assertRaises(StopLoop):
                self.cmd.handle(url="u", min_interval=0, max_interval=0, reset_hour=reset_hour)
        return send, call

    def test_loop_resets_once_a_day_at_the_reset_hour(self):
        day1_9am = datetime(2026, 12, 21, 9, 5, tzinfo=timezone.utc)
        day2_8am = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
        day2_9am = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)
        day2_930 = datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)
        send, call = self.run_loop([day1_9am, day2_8am, day2_9am, day2_930])
        self.assertEqual(send.call_count, 4)
        # Not on the start day, not before 9, exactly once on day 2.
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.args[0], "reset_demo")

    def test_loop_never_resets_when_disabled(self):
        day2_9am = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)
        _, call = self.run_loop(
            [datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc), day2_9am], reset_hour=-1
        )
        call.assert_not_called()

    def test_loop_survives_a_failed_send(self):
        now = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)
        send, _ = self.run_loop([now, now], send_side_effect=[OSError("refused"), None])
        self.assertEqual(send.call_count, 2)
        self.assertIn("send failed", self.cmd.stderr._out.getvalue())
