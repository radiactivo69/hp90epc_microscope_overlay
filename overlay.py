import argparse
import sys
import threading
import time
import cv2
import serial
from datetime import datetime

from multimeter_hp90epc import parse_packet, sync_packet

DEFAULT_PORT  = "/dev/ttyUSB0"
DEFAULT_VIDEO = "/dev/video2"
DEFAULT_BAUD  = 2400

OVERLAY_FONT       = cv2.FONT_HERSHEY_SIMPLEX
OVERLAY_SCALE      = 1.4
OVERLAY_THICKNESS  = 2
OVERLAY_COLOR      = (255, 255, 255)
OVERLAY_BG_COLOR   = (0, 0, 0)
OVERLAY_PADDING    = 12
OVERLAY_MARGIN     = 20
OVERLAY_BG_ALPHA   = 0.55


def serial_reader(port, baud, state, lock, stop_event):
    """Lee el multimetro en background y actualiza state['reading']."""
    try:
        with serial.Serial(port, baud, bytesize=8, parity='N', stopbits=1, timeout=2) as ser:
            while not stop_event.is_set():
                pkt = sync_packet(ser)
                if pkt:
                    result = parse_packet(pkt)
                    if result:
                        with lock:
                            state['reading'] = result
    except serial.SerialException as e:
        with lock:
            state['reading'] = f"Error serial: {e}"
        stop_event.set()


def draw_overlay(frame, text):
    (tw, th), baseline = cv2.getTextSize(text, OVERLAY_FONT, OVERLAY_SCALE, OVERLAY_THICKNESS)
    x = OVERLAY_MARGIN
    y = OVERLAY_MARGIN + th

    # Rectangulo de fondo semitransparente
    pad = OVERLAY_PADDING
    x1, y1 = x - pad, y - th - pad
    x2, y2 = x + tw + pad, y + baseline + pad

    overlay = frame.copy()
    cv2.rectangle(overlay, (x1, y1), (x2, y2), OVERLAY_BG_COLOR, -1)
    cv2.addWeighted(overlay, OVERLAY_BG_ALPHA, frame, 1 - OVERLAY_BG_ALPHA, 0, frame)

    # Sombra + texto
    cv2.putText(frame, text, (x + 2, y + 2), OVERLAY_FONT, OVERLAY_SCALE, (0, 0, 0), OVERLAY_THICKNESS + 1, cv2.LINE_AA)
    cv2.putText(frame, text, (x, y),         OVERLAY_FONT, OVERLAY_SCALE, OVERLAY_COLOR, OVERLAY_THICKNESS, cv2.LINE_AA)


def open_capture(video_arg, width=1920, height=1080):
    """Abre el VideoCapture ya sea por indice numerico o path /dev/videoN."""
    if isinstance(video_arg, str) and video_arg.startswith("/dev/video"):
        try:
            idx = int(video_arg.replace("/dev/video", ""))
        except ValueError:
            idx = video_arg
    else:
        idx = video_arg
    cap = cv2.VideoCapture(idx, cv2.CAP_V4L2)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    return cap


def detect_devices(video_arg, serial_port, width=1920, height=1080):
    print("\n=== Deteccion de dispositivos ===")

    # Video — abrimos y mantenemos abierto para evitar reinicializar el buffer
    cap = open_capture(video_arg, width, height)
    if cap.isOpened():
        # Warm-up: descartar los primeros frames vacíos que emite V4L2 al arrancar
        for _ in range(5):
            cap.read()
            time.sleep(0.05)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        print(f"  [OK] Video:    {video_arg}  ({w}x{h})")
        video_ok = True
    else:
        print(f"  [FALLA] Video: {video_arg} no disponible")
        cap.release()
        cap = None
        video_ok = False

    # Serial
    try:
        with serial.Serial(serial_port, DEFAULT_BAUD, timeout=1):
            print(f"  [OK] Serial:   {serial_port}  ({DEFAULT_BAUD} baud)")
        serial_ok = True
    except serial.SerialException as e:
        print(f"  [FALLA] Serial: {serial_port} — {e}")
        serial_ok = False

    print()
    return video_ok, serial_ok, cap


def main():
    parser = argparse.ArgumentParser(description="Overlay del HP-90EPC sobre video del microscopio.")
    parser.add_argument("--port",  default=DEFAULT_PORT,  help=f"Puerto serie del multimetro (default: {DEFAULT_PORT})")
    parser.add_argument("--video", default=DEFAULT_VIDEO, help=f"Dispositivo de video (default: {DEFAULT_VIDEO})")
    parser.add_argument("--width",  type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--baud",  type=int, default=DEFAULT_BAUD)
    args = parser.parse_args()

    video_ok, serial_ok, cap = detect_devices(args.video, args.port, args.width, args.height)

    if not video_ok:
        print("Error: no se puede abrir la capturadora de video. Abortando.")
        sys.exit(1)

    if not serial_ok:
        print("Advertencia: multimetro no disponible, el overlay mostrara 'Sin señal'.")

    # Estado compartido entre hilos
    state      = {'reading': 'Sin señal'}
    lock       = threading.Lock()
    stop_event = threading.Event()

    if serial_ok:
        t = threading.Thread(target=serial_reader, args=(args.port, args.baud, state, lock, stop_event), daemon=True)
        t.start()

    print(f"Iniciando overlay — 'q': salir  |  's': guardar captura\n")

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                print("Error leyendo frame.")
                break

            with lock:
                reading = state['reading']

            draw_overlay(frame, reading)
            cv2.imshow("Microscopio HP-90EPC", frame)

            key = cv2.waitKey(1) & 0xFF
            if key == ord('q'):
                break
            elif key == ord('s'):
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                fname = f"captura_{ts}.png"
                cv2.imwrite(fname, frame)
                print(f"Guardado: {fname}")

    finally:
        stop_event.set()
        cap.release()
        cv2.destroyAllWindows()


if __name__ == '__main__':
    main()
