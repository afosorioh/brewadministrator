# Alerta de temperatura del chiller por WhatsApp

El proceso revisa cada minuto la última lectura del controlador activo con **ID RS-485 1** (`device_id`, no la llave primaria de PostgreSQL) en el gateway `brewery-main-rpi`. Solo notifica si la temperatura es **mayor a 6,0 °C**. Ignora lecturas con error de sensor, sin datos o con más de diez minutos de antigüedad. Envía un mensaje por episodio; una lectura válida de **6,0 °C o menos** reactiva la alerta. Si arranca y el chiller ya está por encima del límite con una lectura vigente, notifica en el primer chequeo.

El chequeo es independiente de Gunicorn y de la recepción de lecturas. No cambia setpoints, no requiere migraciones y no agrega rutas HTTP. Al revisar la última lectura (no todas las intermedias), no detecta excursiones que hayan empezado y terminado entre dos chequeos. El estado persiste en `/var/lib/brew-chiller-alert`; si Meta rechaza un envío, se reintenta en el siguiente chequeo mientras la condición siga vigente. Una aceptación por Meta no confirma la entrega al teléfono. Un fallo ambiguo de red después de que Meta acepte el mensaje puede causar un duplicado.

## Meta

Reutiliza la línea, `Phone Number ID` y credenciales del `whatsapp-bot`, que ya usa WhatsApp Cloud API, sin modificar ni llamar al proceso del bot. Crea y solicita la aprobación de una plantilla **Utility** en el mismo WhatsApp Business Account (la categoría final la determina Meta). Nombre sugerido: `alerta_temperatura_chiller`, idioma: Español (Colombia), tres variables **posicionales** en el cuerpo, sin botones ni encabezado variable:

> Alerta operativa: el chiller reportó {{1}} °C y superó el límite de {{2}} °C. Lectura registrada el {{3}} (hora local del portal). Revisa el circuito de refrigeración.

Ejemplos de variables: `7.2`, `6.0`, `2026-12-16 14:30:00`. Usa el número móvil de destino con código de país y consentimiento del destinatario. `@afosorioh` no se resuelve como destinatario en esta integración. No reutilices la plantilla del bot para reservas: la finalidad y los parámetros son distintos.

## VPS

Desde la raíz del repositorio, después del `git pull`, confirma el usuario y las rutas de la instalación:

```bash
sudo systemctl show cerveceria.service -p User -p WorkingDirectory -p EnvironmentFiles
```

Las unidades de ejemplo usan `andres` y `/opt/brewadministrator/venv`. Adáptalas si tu instalación es distinta. El chequeador debe usar **la misma base de datos y configuración de Flask** que el portal. Si `cerveceria.service` carga un `EnvironmentFile` para arrancar, añade esa misma línea `EnvironmentFile=` mediante un override del chequeador, antes de su archivo de WhatsApp si necesitas que este último tenga prioridad. No cambies la configuración del bot ni copies sus secretos al repositorio.

```bash
sudo install -d -m 0750 /etc/brewadministrator
sudo touch /etc/brewadministrator/chiller-alert.env
sudo chmod 0600 /etc/brewadministrator/chiller-alert.env
sudoedit /etc/brewadministrator/chiller-alert.env
```

Contenido local (sustituye los valores de ejemplo y usa el mismo código de idioma de la plantilla aprobada):

```ini
WHATSAPP_ACCESS_TOKEN=TOKEN_DE_META
WHATSAPP_PHONE_NUMBER_ID=ID_DE_LA_LINEA_META
WHATSAPP_GRAPH_VERSION=v23.0
CHILLER_ALERT_WHATSAPP_TO=57XXXXXXXXXX
CHILLER_ALERT_GATEWAY_ID=brewery-main-rpi
CHILLER_ALERT_TEMPLATE=alerta_temperatura_chiller
CHILLER_ALERT_TEMPLATE_LANG=es_CO
```

Verifica sin notificar ni modificar el estado, usando el mismo entorno de Flask que el portal (incluido el gateway si difiere del predeterminado):

```bash
venv/bin/flask --app run.py check-temperature-alerts --dry-run
```

La salida indica `normal`, `above-limit`, `no-reading` o `invalid-or-stale-reading`. Cuando la plantilla esté aprobada, habilita el timer (si ya está por encima del umbral puede notificar en el primer minuto):

```bash
sudo install -m 0644 deploy/systemd/brew-chiller-alert.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now brew-chiller-alert.timer
sudo systemctl list-timers brew-chiller-alert.timer
sudo journalctl -u brew-chiller-alert.service -n 30 --no-pager
```

Para pausar las alertas: `sudo systemctl disable --now brew-chiller-alert.timer`. No es necesario reiniciar `cerveceria.service`.

## Cambios bruscos en los demás controladores

El mismo timer puede detectar inversiones en todos los controladores activos, excluyendo el ID RS-485 1 en cualquier gateway. La temperatura debe cambiar **más de 4 °C** en **hasta 30 minutos**, en sentido contrario a la tendencia anterior. Para establecer la tendencia, compara las medianas de dos bloques previos de 15 minutos (al menos dos muestras por bloque y una diferencia mínima de 0,5 °C). No cruza errores de sensor ni huecos de más de 10 minutos y exige que la lectura final esté vigente. El aviso se guarda por controlador y sentido para no repetir ventanas solapadas. La regla no distingue cambios de setpoint intencionales.

Crea una segunda plantilla de Utilidad en el mismo WhatsApp Business Account. Nombre sugerido: `alerta_cambio_temperatura`, idioma `es_CO`, variables posicionales, sin encabezado variable ni botones:

> Alerta de temperatura: el controlador {{1}} {{2}} {{3}} °C en {{4}} minutos, en sentido contrario a la tendencia previa. Lectura final: {{5}} °C. Hora de la lectura: {{6}} (hora local del portal). Revisa el controlador.

Ejemplos, en orden: `Fermentador 2 (brewery-main-rpi/RS-485 2)`, `subió`, `4.5`, `24.0`, `6.5`, `2026-12-16 14:30:00`.

Tras la aprobación, añade al archivo `/etc/brewadministrator/chiller-alert.env`:

```ini
TEMPERATURE_REVERSAL_TEMPLATE=alerta_cambio_temperatura
TEMPERATURE_REVERSAL_TEMPLATE_LANG=es_CO
```

Usa el mismo destinatario de `CHILLER_ALERT_WHATSAPP_TO`. Si se deja vacío el nombre de la segunda plantilla, el envío de estas alertas permanece desactivado. El servicio lee el archivo en cada ejecución: con el timer ya activo no es necesario reinstalarlo. `--dry-run` evalúa las dos reglas sin enviar mensajes ni cambiar el estado.
