import argparse
import sys
import threading
import time
import cv2
import numpy as np
import serial
from datetime import datetime

from multimeter_hp90epc import parse_packet, sync_packet

DEFAULT_PORT  = "/dev/ttyUSB0"
DEFAULT_VIDEO = "/dev/video0"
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

SCOPE_W         = 440
SCOPE_H         = 262       # header(22) + grid(220) + footer(20)
SCOPE_HEADER    = 22        # measurements bar
SCOPE_FOOTER    = 20        # scale labels bar
SCOPE_PLOT_H    = SCOPE_H - SCOPE_HEADER - SCOPE_FOOTER   # 220
SCOPE_HDIV      = 10
SCOPE_VDIV      = 8
SCOPE_BG_ALPHA  = 0.88
SCOPE_COLOR_CH1 = (0, 220, 255)     # yellow BGR
SCOPE_COLOR_CH2 = (255, 220, 0)     # cyan BGR
SCOPE_GRID_CLR  = (55, 55, 55)
SCOPE_BORDER_CLR= (110, 110, 110)
SCOPE_LABEL_CLR = (180, 180, 180)
SCOPE_AUTO_CLR  = (80, 200, 80)     # green
SCOPE_FIXED_CLR = (80, 180, 220)    # orange-ish

WIN = "Microscopio HP-90EPC"


# ── Estado mutable ────────────────────────────────────────────────────────────

ui = {
    'x':       OVERLAY_MARGIN,
    'y':       OVERLAY_MARGIN,
    'scale':   1.4,
    'drag':    False,
    'drag_ox': 0,
    'drag_oy': 0,
    'bbox':    (0, 0, 1, 1),
}

scope_ui = {
    'x':          OVERLAY_MARGIN,
    'y':          100,
    'visible':    True,
    'ch1_on':     True,
    'ch2_on':     True,
    'auto':       True,
    'drag':       False,
    'drag_ox':    0,
    'drag_oy':    0,
    'bbox':       (0, 0, 1, 1),
    'positioned': False,
}


# ── Multímetro overlay ────────────────────────────────────────────────────────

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
        1: (m,                  m),
        2: (frame_w - bw - m,   m),
        3: (m,                  frame_h - bh - m),
        4: (frame_w - bw - m,   frame_h - bh - m),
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
    cv2.putText(frame, text, (tx + 2, ty + 2), OVERLAY_FONT, scale, (0, 0, 0),    OVERLAY_THICKNESS + 1, cv2.LINE_AA)
    cv2.putText(frame, text, (tx,     ty),     OVERLAY_FONT, scale, OVERLAY_COLOR, OVERLAY_THICKNESS,     cv2.LINE_AA)

    ui['bbox'] = (x1, y1, x2, y2)


# ── Scope overlay ─────────────────────────────────────────────────────────────

def _fmt_volts(v):
    a = abs(v)
    if a < 1:
        return f"{v * 1000:.0f}mV"
    return f"{v:.2g}V"


def _fmt_time(t):
    a = abs(t)
    if a < 1e-6:
        return f"{t * 1e9:.0f}ns"
    if a < 1e-3:
        return f"{t * 1e6:.0f}us"
    if a < 1:
        return f"{t * 1e3:.1f}ms"
    return f"{t:.2g}s"


def _fmt_hz(f):
    if f <= 0:
        return "---"
    if f < 1e3:
        return f"{f:.1f}Hz"
    if f < 1e6:
        return f"{f / 1e3:.2f}kHz"
    return f"{f / 1e6:.2f}MHz"


def _samples_to_pts(samples, ylim, x1, plot_y1, w, plot_h):
    n = len(samples)
    xs = np.linspace(x1 + 1, x1 + w - 2, n, dtype=np.float32)
    vmin, vmax = ylim
    vrange = (vmax - vmin) or 1.0
    margin = plot_h * 0.04
    ys = plot_y1 + plot_h - margin - ((samples - vmin) / vrange) * (plot_h - 2 * margin)
    ys = np.clip(ys, plot_y1 + 1, plot_y1 + plot_h - 2).astype(np.float32)
    return np.stack([xs, ys], axis=1).reshape(-1, 1, 2).astype(np.int32)


def draw_scope(frame, scope_state, lock):
    if not scope_ui['visible']:
        return

    fh, fw = frame.shape[:2]
    if not scope_ui['positioned']:
        scope_ui['y'] = fh - SCOPE_H - OVERLAY_MARGIN
        scope_ui['positioned'] = True

    with lock:
        ch1_s   = scope_state.get('ch1_samples')
        ch1_s   = ch1_s.copy() if ch1_s is not None else None
        ch1_yl  = scope_state.get('ch1_ylim',  (-5.0, 5.0))
        ch1_vpp = scope_state.get('ch1_vpp',   0.0)
        ch1_rms = scope_state.get('ch1_vrms',  0.0)
        ch1_frq = scope_state.get('ch1_freq',  0.0)
        ch2_s   = scope_state.get('ch2_samples')
        ch2_s   = ch2_s.copy() if ch2_s is not None else None
        ch2_yl  = scope_state.get('ch2_ylim',  (-5.0, 5.0))
        ch2_vpp = scope_state.get('ch2_vpp',   0.0)
        ch2_rms = scope_state.get('ch2_vrms',  0.0)
        ch2_frq = scope_state.get('ch2_freq',  0.0)
        xlim    = scope_state.get('xlim',      (0.0, 1e-3))
        err     = scope_state.get('scope_error')

    x1 = max(0, min(scope_ui['x'], fw - SCOPE_W))
    y1 = max(0, min(scope_ui['y'], fh - SCOPE_H))
    x2 = x1 + SCOPE_W
    y2 = y1 + SCOPE_H

    plot_y1 = y1 + SCOPE_HEADER
    plot_y2 = plot_y1 + SCOPE_PLOT_H

    # ── Fondo ──
    bg = frame.copy()
    cv2.rectangle(bg, (x1, y1), (x2, y2), (0, 0, 0), -1)
    cv2.addWeighted(bg, SCOPE_BG_ALPHA, frame, 1 - SCOPE_BG_ALPHA, 0, frame)

    # ── Separadores header/footer ──
    cv2.line(frame, (x1, plot_y1), (x2, plot_y1), SCOPE_BORDER_CLR, 1)
    cv2.line(frame, (x1, plot_y2), (x2, plot_y2), SCOPE_BORDER_CLR, 1)
    cv2.rectangle(frame, (x1, y1), (x2, y2), SCOPE_BORDER_CLR, 1)

    # ── Error ──
    if err:
        cv2.putText(frame, f"Scope error: {err[:40]}", (x1 + 6, y1 + SCOPE_H // 2),
                    OVERLAY_FONT, 0.42, (0, 80, 255), 1, cv2.LINE_AA)
        scope_ui['bbox'] = (x1, y1, x2, y2)
        return

    # ── Sin datos ──
    if ch1_s is None and ch2_s is None:
        cv2.putText(frame, "Esperando osciloscopio...", (x1 + 8, plot_y1 + SCOPE_PLOT_H // 2),
                    OVERLAY_FONT, 0.5, SCOPE_LABEL_CLR, 1, cv2.LINE_AA)
        scope_ui['bbox'] = (x1, y1, x2, y2)
        return

    # ── Grilla ──
    for i in range(SCOPE_HDIV + 1):
        gx = x1 + i * SCOPE_W // SCOPE_HDIV
        cv2.line(frame, (gx, plot_y1), (gx, plot_y2), SCOPE_GRID_CLR, 1)
    for i in range(SCOPE_VDIV + 1):
        gy = plot_y1 + i * SCOPE_PLOT_H // SCOPE_VDIV
        cv2.line(frame, (x1, gy), (x2, gy), SCOPE_GRID_CLR, 1)

    # ── Trazas ──
    if ch1_s is not None and scope_ui['ch1_on']:
        pts = _samples_to_pts(ch1_s, ch1_yl, x1, plot_y1, SCOPE_W, SCOPE_PLOT_H)
        cv2.polylines(frame, [pts], False, SCOPE_COLOR_CH1, 1, cv2.LINE_AA)

    if ch2_s is not None and scope_ui['ch2_on']:
        pts = _samples_to_pts(ch2_s, ch2_yl, x1, plot_y1, SCOPE_W, SCOPE_PLOT_H)
        cv2.polylines(frame, [pts], False, SCOPE_COLOR_CH2, 1, cv2.LINE_AA)

    # ── Header: mediciones ──
    lfs = 0.36
    hy  = y1 + 14

    if scope_ui['ch1_on'] and ch1_s is not None:
        label = f"CH1  {_fmt_volts(ch1_vpp)}pp  {_fmt_volts(ch1_rms)}rms  {_fmt_hz(ch1_frq)}"
        cv2.putText(frame, label, (x1 + 4, hy), OVERLAY_FONT, lfs, SCOPE_COLOR_CH1, 1, cv2.LINE_AA)
    elif not scope_ui['ch1_on']:
        cv2.putText(frame, "CH1 OFF", (x1 + 4, hy), OVERLAY_FONT, lfs, (80, 80, 80), 1, cv2.LINE_AA)

    # AUTO / FIXED indicator (top-right)
    auto_label = "AUTO" if scope_ui['auto'] else "FIXED"
    auto_color = SCOPE_AUTO_CLR if scope_ui['auto'] else SCOPE_FIXED_CLR
    (aw, _), _ = cv2.getTextSize(auto_label, OVERLAY_FONT, lfs, 1)
    cv2.putText(frame, auto_label, (x2 - aw - 5, hy), OVERLAY_FONT, lfs, auto_color, 1, cv2.LINE_AA)

    # ── Footer: escala de canales y tiempo ──
    fy = plot_y2 + 14

    if scope_ui['ch1_on']:
        vdiv1 = (ch1_yl[1] - ch1_yl[0]) / SCOPE_VDIV
        cv2.putText(frame, f"CH1 {_fmt_volts(vdiv1)}/div",
                    (x1 + 4, fy), OVERLAY_FONT, lfs, SCOPE_COLOR_CH1, 1, cv2.LINE_AA)

    if scope_ui['ch2_on'] and ch2_s is not None:
        label2 = f"CH2  {_fmt_volts(ch2_vpp)}pp  {_fmt_volts(ch2_rms)}rms  {_fmt_hz(ch2_frq)}"
        # show CH2 measurements in footer if CH1 is also on (header is full)
        if scope_ui['ch1_on']:
            mid_x = x1 + SCOPE_W // 3
            cv2.putText(frame, label2, (mid_x, fy), OVERLAY_FONT, lfs, SCOPE_COLOR_CH2, 1, cv2.LINE_AA)
        else:
            cv2.putText(frame, label2, (x1 + 4, hy), OVERLAY_FONT, lfs, SCOPE_COLOR_CH2, 1, cv2.LINE_AA)

    tdiv = (xlim[1] - xlim[0]) / SCOPE_HDIV
    tstr = _fmt_time(tdiv) + "/div"
    (tw, _), _ = cv2.getTextSize(tstr, OVERLAY_FONT, lfs, 1)
    cv2.putText(frame, tstr, (x2 - tw - 5, fy), OVERLAY_FONT, lfs, SCOPE_LABEL_CLR, 1, cv2.LINE_AA)

    scope_ui['bbox'] = (x1, y1, x2, y2)


# ── Mouse callback ────────────────────────────────────────────────────────────

def mouse_callback(event, x, y, flags, param):
    mx1, my1, mx2, my2 = ui['bbox']
    sx1, sy1, sx2, sy2 = scope_ui['bbox']

    if event == cv2.EVENT_LBUTTONDOWN:
        if mx1 <= x <= mx2 and my1 <= y <= my2:
            ui['drag']    = True
            ui['drag_ox'] = x - mx1
            ui['drag_oy'] = y - my1
        elif sx1 <= x <= sx2 and sy1 <= y <= sy2:
            scope_ui['drag']    = True
            scope_ui['drag_ox'] = x - sx1
            scope_ui['drag_oy'] = y - sy1

    elif event == cv2.EVENT_MOUSEMOVE:
        if ui['drag']:
            ui['x'] = x - ui['drag_ox']
            ui['y'] = y - ui['drag_oy']
        elif scope_ui['drag']:
            scope_ui['x'] = x - scope_ui['drag_ox']
            scope_ui['y'] = y - scope_ui['drag_oy']

    elif event == cv2.EVENT_LBUTTONUP:
        ui['drag']       = False
        scope_ui['drag'] = False


# ── Serial reader ─────────────────────────────────────────────────────────────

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


# ── Scope reader ──────────────────────────────────────────────────────────────

def scope_reader(scope_state, lock, stop_event):
    try:
        import usb.core
        from vds1022 import VDS1022, CH1, CH2, DC

        udev = usb.core.find(idVendor=0x5345, idProduct=0x1234)
        if udev is not None and udev.is_kernel_driver_active(0):
            udev.detach_kernel_driver(0)

        dev = VDS1022()
        dev.set_timerange('1ms')
        dev.set_channel(CH1, range='5v', coupling=DC)
        dev.set_channel(CH2, range='5v', coupling=DC)

        while not stop_event.is_set():
            autorange = scope_ui['auto']
            for frames in dev.fetch_iter(freq=15, autorange=autorange):
                if stop_event.is_set():
                    break
                if scope_ui['auto'] != autorange:
                    break   # autorange toggled — restart generator
                with lock:
                    scope_state['ch1_samples'] = frames.ch1.y()
                    scope_state['ch1_ylim']    = frames.ch1.ylim
                    scope_state['ch1_vpp']     = float(frames.ch1.max() - frames.ch1.min())
                    scope_state['ch1_vrms']    = float(frames.ch1.rms())
                    scope_state['ch1_freq']    = float(frames.ch1.frequency or 0)
                    scope_state['ch2_samples'] = frames.ch2.y()
                    scope_state['ch2_ylim']    = frames.ch2.ylim
                    scope_state['ch2_vpp']     = float(frames.ch2.max() - frames.ch2.min())
                    scope_state['ch2_vrms']    = float(frames.ch2.rms())
                    scope_state['ch2_freq']    = float(frames.ch2.frequency or 0)
                    scope_state['xlim']        = frames.ch1.xlim

    except Exception as e:
        with lock:
            scope_state['scope_error'] = str(e)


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

    try:
        import usb.core
        dev = usb.core.find(idVendor=0x5345, idProduct=0x1234)
        if dev is not None:
            print(f"  [OK] Scope:    OWON VDS1022 (USB 5345:1234)")
            scope_ok = True
        else:
            print(f"  [FALLA] Scope: OWON VDS1022 no encontrado")
            scope_ok = False
    except Exception as e:
        print(f"  [FALLA] Scope: {e}")
        scope_ok = False

    print()
    return video_ok, serial_ok, scope_ok, cap


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Overlay multimetro + osciloscopio sobre video del microscopio.")
    parser.add_argument("--port",     default=DEFAULT_PORT)
    parser.add_argument("--video",    default=DEFAULT_VIDEO)
    parser.add_argument("--baud",     type=int, default=DEFAULT_BAUD)
    parser.add_argument("--width",    type=int, default=1920)
    parser.add_argument("--height",   type=int, default=1080)
    parser.add_argument("--no-scope", action="store_true", help="Deshabilitar overlay del osciloscopio")
    args = parser.parse_args()

    video_ok, serial_ok, scope_ok, cap = detect_devices(args.video, args.port, args.width, args.height)

    if not video_ok:
        print("Error: no se puede abrir la capturadora de video. Abortando.")
        sys.exit(1)
    if not serial_ok:
        print("Advertencia: multimetro no disponible, mostrara 'Sin serial'.")
    if not scope_ok:
        print("Advertencia: osciloscopio no disponible, overlay de scope deshabilitado.")

    state       = {'reading': 'Sin serial'}
    scope_state = {}
    lock        = threading.Lock()
    stop_event  = threading.Event()

    if serial_ok:
        threading.Thread(target=serial_reader,
                         args=(args.port, args.baud, state, lock, stop_event),
                         daemon=True).start()

    use_scope = scope_ok and not args.no_scope
    if use_scope:
        threading.Thread(target=scope_reader,
                         args=(scope_state, lock, stop_event),
                         daemon=True).start()
    else:
        scope_ui['visible'] = False

    cv2.namedWindow(WIN)
    cv2.setMouseCallback(WIN, mouse_callback)

    print("Controles:")
    print("  Arrastrar   — mover widgets con el mouse")
    print("  1 2 3 4     — esquinas para el multimetro")
    print("  + / -       — agrandar / achicar el texto")
    print("  o           — mostrar/ocultar osciloscopio")
    print("  z           — activar/desactivar CH1")
    print("  x           — activar/desactivar CH2")
    print("  a           — toggle AUTO / FIXED range")
    print("  s           — guardar captura PNG")
    print("  q           — salir\n")

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                print("Error leyendo frame.")
                break

            if cv2.getWindowProperty(WIN, cv2.WND_PROP_VISIBLE) < 1:
                break

            fh, fw = frame.shape[:2]

            with lock:
                reading = state['reading']

            clamp_position(fw, fh, reading)
            draw_overlay(frame, reading)

            if use_scope:
                draw_scope(frame, scope_state, lock)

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
            elif key == ord('o'):
                scope_ui['visible'] = not scope_ui['visible']
            elif key == ord('z'):
                scope_ui['ch1_on'] = not scope_ui['ch1_on']
            elif key == ord('x'):
                scope_ui['ch2_on'] = not scope_ui['ch2_on']
            elif key == ord('a'):
                scope_ui['auto'] = not scope_ui['auto']

    finally:
        stop_event.set()
        cap.release()
        cv2.destroyAllWindows()


if __name__ == '__main__':
    main()
