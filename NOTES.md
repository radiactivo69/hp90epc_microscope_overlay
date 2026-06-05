# Notas tecnicas

## Multimetro

- Modelo: HoldPeak HP-90EPC.
- Puerto usado en la prueba: `/dev/ttyUSB0`.
- Configuracion serial: 2400 baud, 8 bits, sin paridad, 1 stop bit.
- El entorno aislado de Codex no expone `/dev/ttyUSB0`; para pruebas reales se ejecuto fuera del sandbox.

## Referencias

- DLTPower: https://github.com/alexmucde/DLTPower
- FS9721-LP3: protocolo serial de 14 bytes a 2400 bps.

## Captura HDMI-USB pendiente

Cuando conectemos la capturadora del microscopio, revisar:

```bash
v4l2-ctl --list-devices
ls -l /dev/video*
```

Si `v4l2-ctl` no esta instalado, se puede probar con OpenCV enumerando indices de camara (`0`, `1`, `2`, ...).

