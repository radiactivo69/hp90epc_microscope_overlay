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

OVERLAY_FONT      = cv2.FONT_HERSHEY_SIMPLEX
OVERLAY_THICKNESS = 2
OVERLAY_COLOR     = (255, 255, 255)
OVERLAY_BG_COLOR  = (0, 0, 0)
OVERLAY_PADDING   = 12
OVERLAY_MARGIN    = 20
OVERLAY_BG_ALPHA  = 0.55
SCALE_MIN         = 0.6
SCALE_MAX         = 5.0
SCALE_STEP        = 0.2

WIN = "Microscopio HP-90EPC"


# ── Estado mutable del overlay ────────────────────────────────────────────────

ui = {
    'x':       OVERLAY_MARGIN,
    'y':       OVERLAY_MARGIN,
    'scale':   1.4,
    'drag':    False,
    'drag_ox': 0,
    'drag_oy': 0,
    'bbox':    (0, 0, 1, 1),   # ultimo rect dibujado (para hit-test del mouse)
}


def text_size(text, scale):
    (tw, th), bl = cv2.getTextSize(text, OVERLAY_FONT, scale, OVERLAY_THICKNESS)
    return tw, th, bl


def box_dims(text, scale):
    tw, th, bl = text_size(text, scale)
    return tw + 2 * OVERLAY_PADDING, th + bl + 2 * OVERLAY_PADDING


def snap_corner(corner, frame_w, frame_h, text):
    bw, bh = box_dims(text, ui['scale'])
    m = OVERLAY_MARGIN
    positions = {
        1: (m,              m),
        2: (frame_w - bw - m, m),
        3: (m,              frame_h - bh - m),
        4: (frame_w - bw - m, frame_h - bh - m),
    }
    ui['x'], ui['y'] = positions[corner]


def clamp_position(frame_w, frame_h, text):
    bw, bh = box_dims(text, ui['scale'])
    ui['x'] = max(0, min(ui['x'], frame_w - bw))
    ui['y'] = max(0, min(ui['y'], frame_h - bh))


def draw_overlay(frame, text):
    scale = ui['scale']
    tw, th, bl = text_size(text, scale)
    pad = OVERLAY_PADDING
    x1 = ui['x']
    y1 = ui['y']
    x2 = x1 + tw + 2 * pad
    y2 = y1 + th + bl + 2 * pad

    bg = frame.copy()
    cv2.rectangle(bg, (x1, y1), (x2, y2), OVERLAY_BG_COLOR, -1)
    cv2.addWeighted(bg, OVERLAY_BG_ALPHA, frame, 1 - OVERLAY_BG_ALPHA, 0, frame)

    tx, ty = x1 + pad, y1 + pad + th
    cv2.putText(frame, text, (tx + 2, ty + 2), OVERLAY_FONT, scale, (0, 0, 0), OVERLAY_THICKNESS + 1, cv2.LINE_AA)
    cv2.putText(frame, text, (tx,     ty),     OVERLAY_FONT, scale, OVERLAY_COLOR, OVERLAY_THICKNESS, cv2.LINE_AA)

    ui['bbox'] = (x1, y1, x2, y2)


def mouse_callback(event, x, y, flags, param):
    x1, y1, x2, y2 = ui['bbox']
    if event == cv2.EVENT_LBUTTONDOWN:
        if x1 <= x <= x2 and y1 <= y <= y2:
            ui['drag']    = True
            ui['drag_ox'] = x - x1
            ui['drag_oy'] = y - y1
    elif event == cv2.EVENT_MOUSEMOVE and ui['drag']:
        ui['x'] = x - ui['drag_ox']
        ui['y'] = y - ui['drag_oy']
    elif event == cv2.EVENT_LBUTTONUP:
        ui['drag'] = False


# ── Serial ────────────────────────────────────────────────────────────────────

def serial_reader(port, baud, state, lock, stop_event):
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


# ── Video ─────────────────────────────────────────────────────────────────────

def open_capture(video_arg, width=1920, height=1080):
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

    cap = open_capture(video_arg, width, height)
    if cap.isOpened():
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

    try:
        with serial.Serial(serial_port, DEFAULT_BAUD, timeout=1):
            print(f"  [OK] Serial:   {serial_port}  ({DEFAULT_BAUD} baud)")
        serial_ok = True
    except serial.SerialException as e:
        print(f"  [FALLA] Serial: {serial_port} — {e}")
        serial_ok = False

    print()
    return video_ok, serial_ok, cap


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Overlay del HP-90EPC sobre video del microscopio.")
    parser.add_argument("--port",   default=DEFAULT_PORT)
    parser.add_argument("--video",  default=DEFAULT_VIDEO)
    parser.add_argument("--baud",   type=int, default=DEFAULT_BAUD)
    parser.add_argument("--width",  type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    args = parser.parse_args()

    video_ok, serial_ok, cap = detect_devices(args.video, args.port, args.width, args.height)

    if not video_ok:
        print("Error: no se puede abrir la capturadora de video. Abortando.")
        sys.exit(1)
    if not serial_ok:
        print("Advertencia: multimetro no disponible, el overlay mostrara 'Sin serial'.")

    state      = {'reading': 'Sin serial'}
    lock       = threading.Lock()
    stop_event = threading.Event()

    if serial_ok:
        threading.Thread(target=serial_reader,
                         args=(args.port, args.baud, state, lock, stop_event),
                         daemon=True).start()

    cv2.namedWindow(WIN)
    cv2.setMouseCallback(WIN, mouse_callback)

    print("Controles:")
    print("  Arrastrar   — mover la lectura con el mouse")
    print("  1 2 3 4     — esquinas: superior-izq, superior-der, inferior-izq, inferior-der")
    print("  + / -       — agrandar / achicar el texto")
    print("  s           — guardar captura PNG")
    print("  q           — salir\n")

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                print("Error leyendo frame.")
                break

            fh, fw = frame.shape[:2]

            with lock:
                reading = state['reading']

            clamp_position(fw, fh, reading)
            draw_overlay(frame, reading)
            cv2.imshow(WIN, frame)

            key = cv2.waitKey(1) & 0xFF
            if key == ord('q'):
                break
            elif key == ord('s'):
                ts    = datetime.now().strftime("%Y%m%d_%H%M%S")
                fname = f"captura_{ts}.png"
                cv2.imwrite(fname, frame)
                print(f"Guardado: {fname}")
            elif key in (ord('+'), ord('=')):
                ui['scale'] = round(min(SCALE_MAX, ui['scale'] + SCALE_STEP), 1)
            elif key == ord('-'):
                ui['scale'] = round(max(SCALE_MIN, ui['scale'] - SCALE_STEP), 1)
            elif key == ord('1'):
                snap_corner(1, fw, fh, reading)
            elif key == ord('2'):
                snap_corner(2, fw, fh, reading)
            elif key == ord('3'):
                snap_corner(3, fw, fh, reading)
            elif key == ord('4'):
                snap_corner(4, fw, fh, reading)

    finally:
        stop_event.set()
        cap.release()
        cv2.destroyAllWindows()


if __name__ == '__main__':
    main()
