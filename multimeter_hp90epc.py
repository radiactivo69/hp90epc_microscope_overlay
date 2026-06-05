import argparse
import serial

PORT = "/dev/ttyUSB0"
BAUD = 2400

# FS9721-LP3 LCD digit patterns used by the HoldPeak HP-90EPC.
# The same mapping is used by DLTPower's calculateNumber().
DIGITS = {
    (0x7, 0x0d): '0',
    (0x0, 0x05): '1',
    (0x5, 0x0b): '2',
    (0x1, 0x0f): '3',
    (0x2, 0x07): '4',
    (0x3, 0x0e): '5',
    (0x7, 0x0e): '6',
    (0x1, 0x05): '7',
    (0x7, 0x0f): '8',
    (0x3, 0x0f): '9',
    (0x0, 0x00): ' ',
}

def decode_digit(hi, lo):
    return DIGITS.get((hi, lo), '?')

def parse_packet(pkt, show_raw=False):
    # Validar que el nibble alto de cada byte coincida con su posición
    for i, b in enumerate(pkt):
        if (b >> 4) != (i + 1):
            return None

    negative = bool(pkt[1] & 0x08)
    ac       = bool(pkt[0] & 0x08)
    dc       = bool(pkt[0] & 0x04)

    d1 = decode_digit(pkt[1] & 0x07, pkt[2] & 0x0f)
    d2 = decode_digit(pkt[3] & 0x07, pkt[4] & 0x0f)
    d3 = decode_digit(pkt[5] & 0x07, pkt[6] & 0x0f)
    d4 = decode_digit(pkt[7] & 0x07, pkt[8] & 0x0f)

    dp1 = bool(pkt[3] & 0x08)
    dp2 = bool(pkt[5] & 0x08)
    dp3 = bool(pkt[7] & 0x08)

    display = d1
    display += ('.' if dp1 else '') + d2
    display += ('.' if dp2 else '') + d3
    display += ('.' if dp3 else '') + d4
    if '?' in display:
        return None

    unit_n  = bool(pkt[9]  & 0x04)
    unit_u  = bool(pkt[9]  & 0x08)
    unit_k  = bool(pkt[9]  & 0x02)
    diode   = bool(pkt[9]  & 0x01)
    unit_m  = bool(pkt[10] & 0x08)
    percent = bool(pkt[10] & 0x04)
    unit_M  = bool(pkt[10] & 0x02)
    beep    = bool(pkt[10] & 0x01)
    farads  = bool(pkt[11] & 0x08)
    ohms    = bool(pkt[11] & 0x04)
    rel     = bool(pkt[11] & 0x02)
    hold    = bool(pkt[11] & 0x01)
    amps    = bool(pkt[12] & 0x08)
    volts   = bool(pkt[12] & 0x04)
    hz      = bool(pkt[12] & 0x02)
    low_bat = bool(pkt[12] & 0x01)

    prefix = 'n' if unit_n else ('u' if unit_u else ('m' if unit_m else ('k' if unit_k else ('M' if unit_M else ''))))

    if volts:    unit = 'V'
    elif amps:   unit = 'A'
    elif ohms:   unit = 'Ohm'
    elif hz:     unit = 'Hz'
    elif farads: unit = 'F'
    elif percent:unit = '%'
    elif diode:  unit = 'Diodo'
    elif beep:   unit = 'Beep'
    else:        unit = ''

    mode = 'AC' if ac else ('DC' if dc else '')
    sign = '-' if negative else ''

    result = f"{sign}{display} {prefix}{unit}"
    if mode:     result += f"  [{mode}]"
    if hold:     result += "  [HOLD]"
    if rel:      result += "  [REL]"
    if low_bat:  result += "  [BATERIA BAJA]"
    if show_raw: result += "  raw=" + pkt.hex(" ")

    return result

def sync_packet(ser):
    """Sincroniza buscando el primer byte con nibble alto = 0x1."""
    while True:
        b = ser.read(1)
        if b and (b[0] >> 4) == 0x1:
            rest = ser.read(13)
            if len(rest) == 13:
                return bytes([b[0]]) + rest

def main():
    parser = argparse.ArgumentParser(description="Lee un multimetro HoldPeak HP-90EPC por USB serial.")
    parser.add_argument("--port", default=PORT)
    parser.add_argument("--baud", type=int, default=BAUD)
    parser.add_argument("--raw", action="store_true", help="muestra tambien la trama cruda")
    args = parser.parse_args()

    print(f"HoldPeak HP-90EPC - {args.port} @ {args.baud} baud")
    print("Ctrl+C para salir\n")
    with serial.Serial(args.port, args.baud, bytesize=8, parity='N', stopbits=1, timeout=2) as ser:
        while True:
            pkt = sync_packet(ser)
            if pkt:
                result = parse_packet(pkt, args.raw)
                if result:
                    print(f"\r{result:<50}", end='', flush=True)

if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print("\nCerrado.")
