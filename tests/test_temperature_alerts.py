from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import requests

from app.services.temperature_alerts import AlertError, check_chiller, send_whatsapp_alert


class ChillerAlertTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 16, 19, 30)
        self.controller = SimpleNamespace(
            id=42, ultima_lectura_en=self.now, error_sensor=False,
            temperatura_actual_c=Decimal("7.2"),
        )
        self.send = Mock()
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def check(self, dry_run=False):
        return check_chiller(self.controller, self.now, self.directory, self.send, dry_run)

    def test_alert_once_then_rearm_at_threshold(self):
        self.controller.temperatura_actual_c = Decimal("6.0")
        self.assertEqual(self.check(), "unchanged")
        self.controller.temperatura_actual_c = Decimal("6.1")
        self.assertEqual(self.check(), "sent")
        self.assertEqual(self.check(), "unchanged")
        self.controller.temperatura_actual_c = Decimal("6.0")
        self.assertEqual(self.check(), "rearmed")
        self.controller.temperatura_actual_c = Decimal("7.2")
        self.assertEqual(self.check(), "sent")
        self.assertEqual(self.send.call_count, 2)

    def test_sensor_error_stale_and_future_readings_are_ignored(self):
        self.controller.error_sensor = True
        self.assertEqual(self.check(), "invalid-or-stale-reading")
        self.controller.error_sensor = False
        for minutes in (-11, 6):
            self.controller.ultima_lectura_en = self.now + timedelta(minutes=minutes)
            self.assertEqual(self.check(), "invalid-or-stale-reading")
        self.send.assert_not_called()
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_failed_send_is_not_recorded(self):
        self.send.side_effect = [AlertError("failed"), None]
        with self.assertRaises(AlertError):
            self.check()
        self.assertEqual(self.check(), "sent")

    def test_dry_run_does_not_send_or_touch_state(self):
        self.assertEqual(self.check(dry_run=True), "above-limit: 7.2 °C")
        self.send.assert_not_called()
        self.assertEqual(list(self.directory.iterdir()), [])


class WhatsAppTransportTest(unittest.TestCase):
    env = {
        "WHATSAPP_ACCESS_TOKEN": "test-token",
        "WHATSAPP_PHONE_NUMBER_ID": "12345",
        "CHILLER_ALERT_WHATSAPP_TO": "+15550100123",
    }

    @patch("app.services.temperature_alerts.requests.post")
    def test_sends_template_using_international_number(self, post):
        response = post.return_value
        response.status_code = 200
        response.json.return_value = {"messages": [{"id": "wamid.test"}]}
        send_whatsapp_alert(Decimal("7.2"), "2026-12-16 14:30:00", self.env)
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://graph.facebook.com/v23.0/12345/messages")
        self.assertEqual(kwargs["json"]["to"], "15550100123")
        self.assertEqual(kwargs["json"]["type"], "template")
        template = kwargs["json"]["template"]
        self.assertEqual(template["language"], {"code": "es_CO"})
        self.assertEqual(
            [p["text"] for p in template["components"][0]["parameters"]],
            ["7.2", "6.0", "2026-12-16 14:30:00"],
        )

    @patch("app.services.temperature_alerts.requests.post")
    def test_rejects_missing_configuration_without_api_call(self, post):
        with self.assertRaises(AlertError):
            send_whatsapp_alert(Decimal("7.2"), "2026-12-16 14:30:00", {})
        post.assert_not_called()

    @patch("app.services.temperature_alerts.requests.post")
    def test_network_error_does_not_include_sensitive_details(self, post):
        post.side_effect = requests.Timeout("test-token")
        with self.assertRaises(AlertError) as error:
            send_whatsapp_alert(Decimal("7.2"), "2026-12-16 14:30:00", self.env)
        self.assertNotIn("test-token", str(error.exception))
