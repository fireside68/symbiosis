"""
Play the part of a fleet of devices so the public demo never sits still.
Every so often it POSTs a believable alert to /ingest/ over real HTTP, the
same door a physical sensor would use, so each one goes through the whole
pipeline and lands on open dashboards live. Once a day it resets the demo.

It talks HTTP rather than calling the task directly on purpose: with the
in-memory channel layer, only the web server's own process can reach the
websocket subscribers.

Usage: python manage.py simulate_alerts --url http://localhost:8080/ingest/
"""
import json
import random
import time
import urllib.request
from datetime import datetime, timezone

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand

from events.models import Tenant

# (tenant, source_id, source_type, message, severity)
SCENARIOS = [
    ("Acme Robotics", "ids-01", "ids", "Port scan detected from 10.0.4.{n}", "high"),
    ("Acme Robotics", "ids-01", "ids", "SSH brute force against build server ({n} attempts)", "high"),
    ("Acme Robotics", "ids-03", "ids", "Unusual DNS volume from workstation WS-{n}", "medium"),
    ("Acme Robotics", "cam-14", "camera", "Motion in restricted bay {n}", "medium"),
    ("Acme Robotics", "cam-02", "camera", "Camera feed lost on dock {n}", "high"),
    ("Acme Robotics", "robot-07", "robot", "E-stop triggered on floor {n}", "critical"),
    ("Acme Robotics", "robot-11", "robot", "Robot left its geofence near aisle {n}", "high"),
    ("Acme Robotics", "robot-11", "robot", "Firmware checksum mismatch on boot", "critical"),
    ("Acme Robotics", "reader-22", "card_reader", "Tailgating detected at loading dock door {n}", "high"),
    ("Acme Robotics", "reader-04", "card_reader", "Badge #{n} denied 3 times at server room", "medium"),
    ("Acme Robotics", "fw-01", "firewall", "Blocked outbound traffic to TOR exit node", "medium"),
    ("Acme Robotics", "fw-01", "firewall", "Config change on edge firewall outside change window", "low"),
    ("Globex Industrial", "fw-02", "firewall", "Outbound connection to known C2 IP", "critical"),
    ("Globex Industrial", "reader-09", "card_reader", "Badge used outside shift hours", "low"),
]


class Command(BaseCommand):
    help = "Continuously send simulated device alerts to /ingest/ and reset the demo daily."

    def add_arguments(self, parser):
        parser.add_argument("--url", default="http://localhost:8000/ingest/")
        parser.add_argument("--min-interval", type=float, default=45)
        parser.add_argument("--max-interval", type=float, default=120)
        parser.add_argument(
            "--reset-hour", type=int, default=9,
            help="UTC hour to reset the demo each day; -1 to never reset.",
        )

    def handle(self, *args, url, min_interval, max_interval, reset_hour, **options):
        last_reset_day = datetime.now(timezone.utc).date()
        self.stdout.write(f"Simulating alerts to {url} every {min_interval}-{max_interval}s")
        while True:
            time.sleep(random.uniform(min_interval, max_interval))

            now = datetime.now(timezone.utc)
            if reset_hour >= 0 and now.hour == reset_hour and now.date() != last_reset_day:
                call_command("reset_demo", stdout=self.stdout)
                last_reset_day = now.date()

            try:
                self.send_one(url)
            except Exception as exc:  # keep simulating through a blip or restart
                self.stderr.write(f"send failed: {exc}")

    def send_one(self, url):
        tenant_name, source_id, source_type, message, severity = random.choice(SCENARIOS)
        tenant = Tenant.objects.filter(name=tenant_name).first()
        if tenant is None:
            return  # seed_demo hasn't run yet
        body = json.dumps({
            "tenant_id": tenant.id,
            "source_id": source_id,
            "source_type": source_type,
            "payload": {
                "message": message.format(n=random.randint(2, 40)),
                "severity": severity,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        }).encode()
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/json", "X-Api-Key": settings.INGEST_API_KEY},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.stdout.write(f"{tenant_name}: {source_id} -> HTTP {resp.status}")
