"""Read-only projection of the logical desktop reported by Mutter."""
from dataclasses import dataclass
from pathlib import Path

from gi.repository import Gio

MUTTER = "org.gnome.Mutter.DisplayConfig"
MUTTER_PATH = "/org/gnome/Mutter/DisplayConfig"


@dataclass(frozen=True)
class Screen:
    port: str
    number: int
    model: str
    primary: bool
    x: float
    y: float
    width: float
    height: float


def screens(state, lid_closed):
    _, outputs, logical, properties = state
    # GNOME Settings numbers usable built-ins first, then external outputs
    # in Mutter order, independently of the current position and primary flag.
    ordered = sorted(outputs, key=lambda out: not out[2].get("is-builtin", False))
    usable = [out for out in ordered if not (lid_closed and out[2].get("is-builtin", False))]
    by_port = {}
    for index, ((port, _, model, _), modes, _) in enumerate(usable, start=1):
        for _, width, height, _, _, _, flags in modes:
            if flags.get("is-current"):
                by_port[port] = (index, model, width, height)
                break
    result = []
    for x, y, scale, transform, primary, specs, _ in logical:
        ports = [spec[0] for spec in specs if spec[0] in by_port]
        if not ports:
            continue
        _, _, w, h = by_port[ports[0]]
        if transform % 2:
            w, h = h, w
        factor = scale if properties.get("layout-mode", 1) == 1 else 1
        w, h = w / factor, h / factor
        # Mirrored outputs share one logical rectangle. Split its buttons.
        for n, port in enumerate(ports):
            number, model, _, _ = by_port[port]
            result.append(Screen(port, number, model, primary, x + n*w/len(ports), y,
                                 w/len(ports), h))
    return tuple(sorted(result, key=lambda s: (s.y, s.x, s.number)))


def current(session):
    state = session.call_sync(MUTTER, MUTTER_PATH, MUTTER, "GetCurrentState",
                              None, None, Gio.DBusCallFlags.NONE, 2200, None).unpack()
    try:
        closed = any("closed" in p.read_text() for p in Path("/proc/acpi/button/lid").glob("*/state"))
    except OSError:
        closed = False
    return screens(state, closed)


def rectangles(items, width, height):
    if not items or width <= 0 or height <= 0:
        return {}
    x0 = min(s.x for s in items)
    y0 = min(s.y for s in items)
    w = max(s.x + s.width for s in items) - x0
    h = max(s.y + s.height for s in items) - y0
    scale = min(width / w, height / h)
    dx, dy = (width - scale*w)/2, (height - scale*h)/2
    return {s.port: (round(dx + (s.x-x0)*scale) + 1, round(dy + (s.y-y0)*scale) + 1,
                     max(1, round(s.width*scale)-2), max(1, round(s.height*scale)-2))
            for s in items}
