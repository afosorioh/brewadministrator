import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.services.temperature_reversals import detect_reversal, notify_reversal, send_reversal_alert


class ReversalTests(unittest.TestCase):
    pivot = datetime(2026, 12, 16, 14, 0)

    def series(self, values, sign=1):
        return [SimpleNamespace(
            observado_en=self.pivot + timedelta(minutes=minute),
            temperatura_c=sign * Decimal(value), error_sensor=False,
        ) for minute, value in values]

    def example(self, sign=1, final="6.5", minute=24):
        return self.series([
            (-30, "4"), (-24, "3.8"), (-18, "3.6"), (-12, "2.8"),
            (-6, "2.4"), (0, "2"), (8, "3"), (16, "4"), (minute, final),
        ], sign)

    def test_both_directions(self):
        for sign in (-1, 1):
            rows = self.example(sign)
            event = detect_reversal(rows, rows[-1].observado_en)
            self.assertEqual(event.delta, sign * Decimal("4.5"))
            self.assertEqual(event.started_at, self.pivot)

    def test_exact_threshold_and_over_30_minutes_do_not_alert(self):
        for rows in (self.example(final="6"), self.example(minute=31)):
            self.assertIsNone(detect_reversal(rows, rows[-1].observado_en))

    def test_fault_gap_stale_or_steady_rise_do_not_alert(self):
        rows = self.example()
        self.assertIsNone(detect_reversal(rows, rows[-1].observado_en + timedelta(minutes=11)))
        self.assertIsNone(detect_reversal(rows[:6] + rows[-1:], rows[-1].observado_en))
        rows[6].error_sensor = True
        self.assertIsNone(detect_reversal(rows, rows[-1].observado_en))
        rows = self.series([(i * 5, i) for i in range(10)])
        self.assertIsNone(detect_reversal(rows, rows[-1].observado_en))

    def test_overlap_only_sends_once_and_state_is_per_controller(self):
        rows = self.example()
        event = detect_reversal(rows, rows[-1].observado_en)
        sender = Mock()
        with TemporaryDirectory() as temp:
            state = Path(temp)
            self.assertTrue(notify_reversal(2, event, state, sender))
            self.assertFalse(notify_reversal(2, event, state, sender))
            self.assertTrue(notify_reversal(3, event, state, sender))
        self.assertEqual(sender.call_count, 2)

    @patch("app.services.temperature_reversals._send_template")
    def test_template_parameter_order(self, send):
        rows = self.example()
        event = detect_reversal(rows, rows[-1].observado_en)
        env = {"TEMPERATURE_REVERSAL_TEMPLATE": "alerta_cambio_temperatura"}
        send_reversal_alert("Fermentador 2", event, "14:24", env)
        send.assert_called_once_with(env, "alerta_cambio_temperatura", "es_CO",
                                     ("Fermentador 2", "subió", "4.5", "24.0", "6.5", "14:24"))
