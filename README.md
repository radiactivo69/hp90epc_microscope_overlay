# HP-90EPC Microscope Overlay

Proyecto para leer un multimetro HoldPeak HP-90EPC por USB serial y usar esa medida como superposicion sobre una imagen/video capturado desde un microscopio por HDMI a USB.

## Estado actual

- Multimetro detectado como `/dev/ttyUSB0`.
- Protocolo: FS9721-LP3, 14 bytes, 2400 baud, 8N1.
- Lector probado con medidas reales en DC:
  - `-009.5 mV [DC]`
  - `3.488 V [DC]`
  - `1.624 V [DC]`
- El lector descarta tramas transitorias con digitos no decodificables.

## Uso del lector del multimetro

```bash
python3 multimeter_hp90epc.py
```

Con trama cruda:

```bash
python3 multimeter_hp90epc.py --raw
```

Con otro puerto:

```bash
python3 multimeter_hp90epc.py --port /dev/ttyUSB1
```

## Proximo paso

Crear una aplicacion que:

1. Abra la capturadora HDMI-USB del microscopio, normalmente `/dev/video0` o similar.
2. Lea continuamente la medida del HP-90EPC desde `/dev/ttyUSB0`.
3. Dibuje la medida sobre el frame de video.
4. Muestre la imagen en pantalla y, si hace falta, permita guardar capturas.

Dependencias probables para el siguiente paso:

- `pyserial`
- `opencv-python`

