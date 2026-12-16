import os
from pathlib import Path

import click
from app.extensions import db
from app.models import ControladorTemperatura, Rol

def register_cli(app):
    @app.cli.command("seed-roles")
    def seed_roles():
        """Crea los roles base: ADMIN, GESTOR, SUPERVISOR"""
        created = 0
        for name in ["ADMIN", "GESTOR", "SUPERVISOR"]:
            if not Rol.query.filter_by(nombre=name).first():
                db.session.add(Rol(nombre=name))
                created += 1
        db.session.commit()
        click.echo(f"Roles creados: {created}")

    @app.cli.command("check-temperature-alerts")
    @click.option("--dry-run", is_flag=True, help="Evalúa sin enviar ni guardar estado.")
    def check_temperature_alerts(dry_run):
        """Evalúa la última lectura del chiller y notifica por WhatsApp."""
        from app.services.temperature_alerts import (
            AlertError, check_chiller, send_whatsapp_alert,
        )
        from app.utils.datetime_utils import format_local_datetime, utc_now

        gateway_id = os.environ.get("CHILLER_ALERT_GATEWAY_ID", "brewery-main-rpi")
        controller = ControladorTemperatura.query.filter_by(
            gateway_id=gateway_id, device_id=1, activo=True,
        ).one_or_none()
        state_directory = os.environ.get("STATE_DIRECTORY")
        if not dry_run and not state_directory:
            raise click.ClickException("Configure STATE_DIRECTORY o ejecute con systemd.")

        def send(temperature, observed_at):
            send_whatsapp_alert(temperature, format_local_datetime(observed_at), os.environ)

        try:
            outcome = check_chiller(
                controller, utc_now(), Path(state_directory or "."), send, dry_run,
            )
        except (AlertError, OSError) as error:
            raise click.ClickException(str(error)) from None
        if dry_run or outcome in {"sent", "rearmed"}:
            click.echo(outcome)
