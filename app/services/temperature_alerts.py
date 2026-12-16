"""Temperature alert state and WhatsApp Cloud API transport."""

import fcntl
import os
import re
import tempfile
from datetime import timedelta
from decimal import Decimal

import requests


LIMIT_C = Decimal("6.0")
MAX_AGE = timedelta(minutes=10)


class AlertError(RuntimeError):
    pass


def send_whatsapp_alert(temperature, local_time, env):
    _send_template(
        env, env.get("CHILLER_ALERT_TEMPLATE", "alerta_temperatura_chiller"),
        env.get("CHILLER_ALERT_TEMPLATE_LANG", "es_CO"),
        (f"{temperature:.1f}", f"{LIMIT_C:.1f}", local_time),
    )


def _send_template(env, template, language, parameters):
    token = env.get("WHATSAPP_ACCESS_TOKEN", "").strip()
    sender = env.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    version = env.get("WHATSAPP_GRAPH_VERSION", "v23.0").strip()
    recipient = env.get("CHILLER_ALERT_WHATSAPP_TO", "").strip().removeprefix("+")
    template = template.strip()
    language = language.strip()
    if not (
        token and re.fullmatch(r"[0-9]+", sender)
        and re.fullmatch(r"v[0-9]+\.[0-9]+", version)
        and re.fullmatch(r"[1-9][0-9]{7,14}", recipient)
        and re.fullmatch(r"[a-z0-9_]+", template)
        and re.fullmatch(r"[a-z]{2,3}(?:_[A-Z]{2})?", language)
    ):
        raise AlertError("Configuración de WhatsApp incompleta o inválida.")

    try:
        response = requests.post(
            f"https://graph.facebook.com/{version}/{sender}/messages",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "messaging_product": "whatsapp",
                "to": recipient,
                "type": "template",
                "template": {
                    "name": template,
                    "language": {"code": language},
                    "components": [{
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": value}
                            for value in parameters
                        ],
                    }],
                },
            },
            timeout=(5, 10),
            allow_redirects=False,
        )
    except requests.RequestException:
        raise AlertError("No se pudo contactar a WhatsApp Cloud API.") from None
    if not 200 <= response.status_code < 300:
        raise AlertError(f"Meta no aceptó la alerta (HTTP {response.status_code}).")
    try:
        message_id = response.json()["messages"][0]["id"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise AlertError("Meta no devolvió un identificador de mensaje.") from None
    if not isinstance(message_id, str) or not message_id:
        raise AlertError("Meta no devolvió un identificador de mensaje.")


def check_chiller(controller, now, state_directory, send, dry_run=False):
    """Alert once per excursion; rearm only on a valid reading at or below 6 °C."""
    if controller is None or controller.ultima_lectura_en is None:
        return "no-reading"
    temperature = controller.temperatura_actual_c
    observed_at = controller.ultima_lectura_en
    if (
        controller.error_sensor or temperature is None
        or not timedelta(minutes=-5) <= now - observed_at <= MAX_AGE
    ):
        return "invalid-or-stale-reading"
    hot = temperature > LIMIT_C
    if dry_run:
        return f"{'above-limit' if hot else 'normal'}: {temperature:.1f} °C"

    state_path = state_directory / f"chiller-{controller.id}.state"
    with state_path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        try:
            state = state_path.read_text(encoding="ascii")
        except FileNotFoundError:
            state = "normal"
        if state not in ("normal", "sent"):
            raise AlertError("Estado de alerta desconocido; revise el archivo de estado.")
        if hot and state == "normal":
            send(temperature, observed_at)
            _write_state(state_path, "sent")
            return "sent"
        if not hot and state == "sent":
            _write_state(state_path, "normal")
            return "rearmed"
        return "unchanged"


def _write_state(path, state):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as temp:
        try:
            temp.write(state)
            temp.close()
            os.replace(temp.name, path)
        finally:
            if os.path.exists(temp.name):
                os.unlink(temp.name)
