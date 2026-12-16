import os
from pathlib import Path

import click
from app.extensions import db
from app.models import ControladorTemperatura, LecturaTemperatura, Rol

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
        """Evalúa el chiller y cambios bruscos en los otros controladores."""
        from app.services.temperature_alerts import (
            AlertError, check_chiller, send_whatsapp_alert,
        )
        from app.services.temperature_reversals import (
            LOOKBACK, detect_reversal, notify_reversal, send_reversal_alert,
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

        now = utc_now()
        state_path = Path(state_directory or ".")
        failed = False
        try:
            outcome = check_chiller(
                controller, now, state_path, send, dry_run,
            )
        except (AlertError, OSError) as error:
            click.echo(f"Chiller: {error}", err=True)
            failed = True
        else:
            if dry_run or outcome in {"sent", "rearmed"}:
                click.echo(f"Chiller: {outcome}")

        if dry_run or os.environ.get("TEMPERATURE_REVERSAL_TEMPLATE", "").strip():
            monitored = ControladorTemperatura.query.filter(
                ControladorTemperatura.activo.is_(True),
                ControladorTemperatura.device_id != 1,
            ).order_by(ControladorTemperatura.id).all()
            for item in monitored:
                readings = LecturaTemperatura.query.filter(
                    LecturaTemperatura.id_controlador == item.id,
                    LecturaTemperatura.observado_en >= now - LOOKBACK,
                ).order_by(
                    LecturaTemperatura.observado_en, LecturaTemperatura.reading_id,
                ).all()
                event = detect_reversal(readings, now)
                label = f"{item.gateway_id}/RS-485 {item.device_id}"
                if dry_run:
                    click.echo(f"{label}: {event.delta:+.1f} °C" if event else f"{label}: sin inversión")
                elif event:
                    def send_event(reversal):
                        send_reversal_alert(
                            f"{item.nombre} ({label})", reversal,
                            format_local_datetime(reversal.observed_at), os.environ,
                        )

                    try:
                        if notify_reversal(item.id, event, state_path, send_event):
                            click.echo(f"{label}: alerta de cambio {event.delta:+.1f} °C enviada")
                    except (AlertError, OSError) as error:
                        click.echo(f"{label}: {error}", err=True)
                        failed = True
        if failed:
            raise click.ClickException("Una o más alertas no pudieron procesarse.")
