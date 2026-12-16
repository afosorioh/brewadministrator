"""Detect sustained temperature trends followed by a sharp reversal."""

import fcntl
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median

from app.services.temperature_alerts import AlertError, MAX_AGE, _send_template, _write_state


WINDOW = timedelta(minutes=30)
MAX_GAP = timedelta(minutes=10)
LOOKBACK = 2 * WINDOW + MAX_AGE
MIN_TREND = Decimal("0.5")
MIN_CHANGE = Decimal("4.0")


@dataclass(frozen=True)
class Reversal:
    started_at: datetime
    observed_at: datetime
    temperature: Decimal
    delta: Decimal


def detect_reversal(readings, now):
    """Evaluate the latest sample, looking back at most 30 min for a pivot."""
    readings = sorted(readings, key=lambda row: row.observado_en)
    if not readings:
        return None
    latest = readings[-1]
    end = latest.observado_en
    if not timedelta(minutes=-5) <= now - end <= MAX_AGE:
        return None

    # Retain only the contiguous valid tail. Do not bridge a sensor fault or gap.
    tail = []
    for row in reversed(readings):
        if row.error_sensor or row.temperatura_c is None:
            break
        if tail and tail[-1].observado_en - row.observado_en > MAX_GAP:
            break
        if tail and tail[-1].observado_en == row.observado_en:
            continue
        tail.append(row)
    candidates = []
    chronological = tail[::-1]
    for index, pivot in enumerate(chronological):
        start = pivot.observado_en
        if not timedelta(0) < end - start <= WINDOW:
            continue
        delta = latest.temperatura_c - pivot.temperatura_c
        if abs(delta) <= MIN_CHANGE:
            continue
        early, late = [], []
        for row in chronological[:index]:
            age = start - row.observado_en
            if age <= WINDOW:
                (early if age > WINDOW / 2 else late).append(row.temperatura_c)
        if min(len(early), len(late)) < 2:
            continue
        late_median = median(late)
        trend = late_median - median(early)
        if (
            (delta > 0 and trend <= -MIN_TREND and pivot.temperatura_c <= late_median)
            or (delta < 0 and trend >= MIN_TREND and pivot.temperatura_c >= late_median)
        ):
            candidates.append(Reversal(start, end, latest.temperatura_c, delta))
    return max(candidates, key=lambda item: abs(item.delta), default=None)


def notify_reversal(controller_id, event, state_directory, send):
    direction = "up" if event.delta > 0 else "down"
    path = state_directory / f"reversal-{controller_id}-{direction}.state"
    with path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        try:
            previous = datetime.fromisoformat(path.read_text(encoding="ascii"))
        except FileNotFoundError:
            previous = None
        except ValueError:
            raise AlertError("Estado de alerta de inversión inválido.") from None
        if previous is not None and event.started_at <= previous:
            return False
        send(event)
        _write_state(path, event.observed_at.isoformat())
        return True


def send_reversal_alert(name, event, local_time, env):
    elapsed = (event.observed_at - event.started_at).total_seconds() / 60
    _send_template(
        env, env.get("TEMPERATURE_REVERSAL_TEMPLATE", ""),
        env.get("TEMPERATURE_REVERSAL_TEMPLATE_LANG", "es_CO"),
        (
            " ".join(name.split()), "subió" if event.delta > 0 else "bajó",
            f"{abs(event.delta):.1f}", f"{elapsed:.1f}",
            f"{event.temperature:.1f}", local_time,
        ),
    )
