"""DDC/CI on the StarTech USB3DOCKHDPC and the direct Philips HDMI display."""

import argparse
from contextlib import contextmanager
import ctypes as ct
from dataclasses import dataclass
import fcntl
from functools import reduce
from operator import xor
import os
from pathlib import Path
import re
import stat
import sys
import time


DRM = Path("/sys/class/drm")
I2C = Path("/sys/class/i2c-dev")
DDC = 0x37
FEATURES = {0x10: "brillo", 0x12: "contraste"}


class NoDisplay(ValueError):
    """No active DisplayLink output. Wait for a hotplug event."""


def check(condition, message):
    if not condition:
        raise ValueError(message)


def get_packet(code):
    check(code in FEATURES, "VCP no permitido")
    data = bytes([0x51, 0x82, 0x01, code])
    return data + bytes([reduce(xor, data, DDC << 1)])


def set_packet(code, value):
    check(code in FEATURES, "VCP no permitido")
    check(type(value) is int and 0 <= value <= 100, "valor fuera de 0–100")
    data = bytes([0x51, 0x84, 0x03, code, 0, value])
    return data + bytes([reduce(xor, data, DDC << 1)])


def parse_reply(code, data):
    check(code in FEATURES, "VCP no permitido")
    check(data[:3] != b"\x6e\x80\xbe", "respuesta DDC NULL")
    check(len(data) == 11 and data[:3] == b"\x6e\x88\x02", "cabecera o longitud inválida")
    check(reduce(xor, data, 0x50) == 0, "checksum DDC inválido")
    check(data[4] == code, "código VCP distinto del solicitado")
    check(data[3] == 0, f"resultado MCCS {data[3]} (1 = no soportado)")
    check(data[5] == 0, "el VCP no es de tipo Set Parameter")
    maximum = int.from_bytes(data[6:8], "big")
    current = int.from_bytes(data[8:10], "big")
    check(0 <= current <= maximum and maximum > 0, "valor o máximo inválido")
    return current, maximum


def validate_edid(data, philips=False):
    check(len(data) >= 128 and len(data) == 128 * (1 + data[126]), "EDID incompleto")
    check(data[:8] == bytes.fromhex("00 ff ff ff ff ff ff 00"), "cabecera EDID inválida")
    for offset in range(0, len(data), 128):
        check(sum(data[offset:offset+128]) % 256 == 0, "checksum EDID inválido")
    check(data[8:12] == bytes.fromhex("41 0c 84 c1" if philips else "36 47 11 24"),
          "fabricante/producto inesperado")
    names = [data[i+5:i+18].strip() for i in range(54, 126, 18)
             if data[i:i+5] == bytes.fromhex("00 00 00 fc 00")]
    check(names == ([b"PHL 247E9Q"] if philips else [b"MGME2430"]), "modelo inesperado")


def firmware(descriptors):
    while descriptors:
        size = descriptors[0]
        check(2 <= size <= len(descriptors), "descriptor USB incompleto")
        item, descriptors = descriptors[:size], descriptors[size:]
        if item[:2] == bytes((16, 0x40)) and item[8:16] == b"EllaDock":
            return "EllaDock " + ".".join(map(str, item[2:5]))
    return "no identificado"


def usb_session(dock):
    """Kernel identity for a live attachment, never a persistent monitor ID."""
    return dock.stat().st_ino, int(read(dock / "busnum")), int(read(dock / "devnum"))


@dataclass(frozen=True)
class Target:
    connector: Path
    adapter: Path
    dock: Path | None
    dev: int
    generation: tuple
    usb: tuple

    @property
    def node(self):
        return Path("/dev") / self.adapter.name

    def verify(self):
        current = identify(self.connector) if self.dock else philips_target(self.connector)
        check(current == self, "cambió la conexión durante la operación")


def read(path):
    return path.read_text(encoding="ascii").strip()


def identify(connector):
    bus = (connector / "ddc").resolve(strict=True)
    parent = bus.parent
    check(re.fullmatch(r"i2c-\d+", bus.name), "bus inesperado")
    check((parent / "driver").resolve(strict=True) == Path("/sys/bus/platform/drivers/evdi"),
          "adaptador ajeno a EVDI")
    check(connector.resolve(strict=True).parents[2] == parent, "enlace DDC incoherente")
    check(read(bus / "name") == "DisplayLink I2C Adapter", "adaptador inesperado")
    dock = (parent / "device").resolve(strict=True)
    check([read(dock / key) for key in ("idVendor", "idProduct", "product")] ==
          ["17e9", "4307", "StarTech USB3DOCKHDPC"], "dock inesperado")
    check(read(connector / "status") == "connected" and read(connector / "enabled") == "enabled",
          "conector inactivo")
    validate_edid((connector / "edid").read_bytes())
    return make_target(connector, bus, dock)


def make_target(connector, bus, dock):
    dev = I2C / bus.name
    check((dev / "device").resolve(strict=True) == bus, "bus i2c-dev distinto")
    major, minor = map(int, read(dev / "dev").split(":"))
    check(major == 89 and bus.name == f"i2c-{minor}", "nodo i2c-dev inesperado")
    generation = tuple(p.stat().st_ino for p in (connector, bus, dev))
    return Target(connector, bus, dock, os.makedev(major, minor), generation,
                  usb_session(dock) if dock else ())


def philips_target(connector):
    check(read(connector / "status") == "connected" and read(connector / "enabled") == "enabled",
          "HDMI inactivo")
    validate_edid((connector / "edid").read_bytes(), philips=True)
    gpu = (connector / "device/device").resolve(strict=True)
    check((gpu / "driver").resolve().name == "nvidia" and read(gpu / "vendor") == "0x10de",
          "GPU inesperada")
    # This NVIDIA driver exposes no DRM ddc symlink. Adapter 7 is a candidate
    # on this GPU, never a /dev/i2c-N number. Each open checks its actual EDID.
    candidates = [p for p in gpu.glob("i2c-*") if read(p / "name").startswith("NVIDIA i2c adapter 7 at ")]
    check(len(candidates) == 1, "sin adaptador NVIDIA inequívoco")
    return make_target(connector, candidates[0], None)


def desktop_targets(*, allow_single=True):
    try:
        targets = discover(allow_single=allow_single)
    except NoDisplay:
        targets = []
    for connector in DRM.glob("card*-HDMI-A-1"):
        if read(connector / "enabled") != "enabled":
            continue
        try:
            targets.append(philips_target(connector))
        except (ValueError, OSError):
            # Another HDMI model must never be treated as the Philips.
            continue
    if not targets:
        raise NoDisplay("Sin monitores DDC/CI compatibles activos")
    return targets


def discover(*, allow_single=False):
    targets = []
    for path in sorted(DRM.glob("card*-*")):
        if not (path / "ddc").is_symlink():
            continue
        parent = (path / "ddc").resolve().parent
        if (parent / "driver").resolve() != Path("/sys/bus/platform/drivers/evdi"):
            continue
        if read(path / "status") == "connected" and read(path / "enabled") == "enabled":
            targets.append(identify(path))
    if not targets and allow_single:
        raise NoDisplay("Esperando un Master-G activo en el dock StarTech.")
    check((len(targets) == 2 or (allow_single and len(targets) == 1))
          and len({item.dev for item in targets}) == len(targets)
          and len({(item.dock, item.usb) for item in targets}) == 1,
          "revisa los MGME2430 activos y sus buses en el mismo StarTech")
    return targets


# Linux UAPI, linux/i2c-dev.h and linux/i2c.h. One STOP per ioctl.
I2C_SLAVE, I2C_RDWR, I2C_M_RD = 0x703, 0x707, 1


class Message(ct.Structure):
    _fields_ = [("addr", ct.c_uint16), ("flags", ct.c_uint16), ("length", ct.c_uint16),
                ("buf", ct.POINTER(ct.c_ubyte))]


class Transfer(ct.Structure):
    _fields_ = [("msgs", ct.POINTER(Message)), ("nmsgs", ct.c_uint32)]


def match_philips(fd, expected):
    # Standard EDID read at offset zero with repeated START. No EEPROM data write.
    fcntl.ioctl(fd, I2C_SLAVE, 0x50)
    offset = (ct.c_ubyte * 1)()
    block = (ct.c_ubyte * 128)()
    messages = (Message * 2)(Message(0x50, 0, 1, offset), Message(0x50, I2C_M_RD, 128, block))
    count = fcntl.ioctl(fd, I2C_RDWR, Transfer(messages, 2), True)
    check(count == 2 and bytes(block) == expected, "el EDID del bus no corresponde al Philips")


@contextmanager
def opened(target):
    target.verify()
    if not target.dock:
        edid = (target.connector / "edid").read_bytes()
        validate_edid(edid, philips=True)
    fd = os.open(target.node, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        check(stat.S_ISCHR(info.st_mode) and info.st_rdev == target.dev, "nodo incorrecto")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check(target.adapter.stat().st_ino == target.generation[1], "adaptador sustituido")
        if target.dock:
            check(usb_session(target.dock) == target.usb, "el dock se volvió a enumerar")
        else:
            match_philips(fd, edid[:128])
        fcntl.ioctl(fd, I2C_SLAVE, DDC)  # Refuse a busy address. Never FORCE.
        yield fd
    finally:
        os.close(fd)


def exchange(fd, data=None):
    # Initialize every byte even on reads. EVDI can report completion on timeout.
    payload = bytes(11) if data is None else data
    buf = (ct.c_ubyte * len(payload)).from_buffer_copy(payload)
    message = Message(DDC, I2C_M_RD if data is None else 0, len(buf), buf)
    args = Transfer(ct.pointer(message), 1)
    start = time.monotonic_ns()
    count = fcntl.ioctl(fd, I2C_RDWR, args, True)
    elapsed = (time.monotonic_ns() - start) / 1e6
    check(count == 1, f"I2C_RDWR devolvió {count} mensajes")
    return bytes(buf), elapsed


def get_value(target, code, verbose=False):
    # Never read a DRM attribute or wait for a person while holding i2c-dev.
    with opened(target) as fd:
        _, tx = exchange(fd, get_packet(code))
        time.sleep(0.060)
        reply, rx = exchange(fd)
    time.sleep(0.050)
    target.verify()
    if verbose:
        print(f"  VCP 0x{code:02x} {FEATURES[code]} · TX {tx:.1f} ms, RX {rx:.1f} ms · "
              f"{reply.hex(' ')}", flush=True)
    return parse_reply(code, reply)


def sample(targets):
    result = {}
    for item in targets:
        for code in FEATURES:
            value, maximum = get_value(item, code)
            check(maximum == 100, "escala inesperada, se requieren máximos de 100")
            result[item, code] = value
    return result


def set_checked(target, code, old, value, cancelled=None, attempts=None):
    packet = set_packet(code, value)
    check(get_value(target, code) == (old, 100), "valor inicial cambiado, vuelve a leer")
    if value != old:
        with opened(target) as fd:
            check(cancelled is None or not cancelled.is_set(), "operación cancelada")
            if attempts is not None:
                attempts[target, code] = value
            exchange(fd, packet)
        time.sleep(0.120)
    current, maximum = get_value(target, code)
    check((current, maximum) == (value, 100),
          f"se solicitó {value}, el monitor devolvió {current}/{maximum}")
    return current


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["list", "probe"], nargs="?", default="list")
    args = cli.parse_args()
    targets = desktop_targets()
    dock = next((t.dock for t in targets if t.dock), None)
    if dock:
        print(f"StarTech USB3DOCKHDPC 17e9:4307 · bcdDevice {read(dock / 'bcdDevice')} · "
              f"descriptor {firmware((dock / 'descriptors').read_bytes())}")
    for item in targets:
        model = "MRG MGME2430" if item.dock else "PHL 247E9Q"
        print(f"{item.connector.name} · {item.node} · {model}")
    if args.action == "list":
        return 0
    valid = 0
    for item in targets:
        print(f"Get VCP · {item.connector.name} · {item.node}", flush=True)
        for code in FEATURES:
            try:
                current, maximum = get_value(item, code, verbose=True)
            except ValueError as error:
                item.verify()
                print(f"  Sin valor verificado: {error}")
            else:
                print(f"  {FEATURES[code]} = {current}/{maximum}")
                valid += 1
    total = len(targets) * len(FEATURES)
    print(f"Lecturas VCP válidas: {valid}/{total} ({len(targets)} monitores)")
    return 0 if valid == total else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        sys.exit(f"Detenido: {error}")
