#!/usr/bin/python3 -IB
"""Control físico de pantallas en GNOME mediante DDC/CI."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
from threading import Event

if os.geteuid() == 0:
    sys.exit("Abre Monitores como usuario de escritorio, sin sudo.")

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

sys.path.append(str(Path(__file__).resolve().parent))
import control
from monitor import FEATURES, NoDisplay


from layout import MUTTER, MUTTER_PATH, current, rectangles
LOGIN = "org.freedesktop.login1"
RETRY_MS = (1200, 2400, 4800, 9600, 14400)


MAP_CSS = b"""
.monitor-map {
  background-color: alpha(@window_fg_color, 0.075);
  border-radius: 14px;
}
button.screen {
  border: 1px solid alpha(@window_fg_color, .18);
  border-radius: 6px;
  padding: 0;
  min-width: 0;
  min-height: 0;
  background: @window_bg_color;
  box-shadow: none;
}
button.screen:hover { background: mix(@window_bg_color, @accent_bg_color, 0.12); }
button.screen:checked {
  background: mix(@window_bg_color, @accent_bg_color, 0.24);
  border-color: @accent_bg_color;
  box-shadow: inset 0 0 0 1px @accent_bg_color;
}
button.screen.primary { box-shadow: inset 0 7px rgba(0,0,0,.9); }
button.screen.primary:checked {
  box-shadow: inset 0 7px rgba(0,0,0,.9), inset 0 0 0 1px @accent_bg_color;
}
.screen-number {
  font-size: 15px;
  font-weight: 800;
  min-width: 26px;
  min-height: 26px;
  border-radius: 99px;
  background-color: @window_fg_color;
  color: @window_bg_color;
}
button.screen:checked .screen-number {
  background-color: @accent_bg_color;
  color: @accent_fg_color;
}
"""


class MonitorMap(Gtk.Overlay):
    """Buttons over a scaled, non-editable projection of the GNOME desktop."""
    def __init__(self, select):
        super().__init__()
        self.add_css_class("monitor-map")
        self.select = select
        self.items = ()
        self.buttons = {}
        canvas = Gtk.DrawingArea(content_height=144)
        self.set_child(canvas)
        self.surface = Gtk.Fixed()
        self.add_overlay(self.surface)
        self.set_clip_overlay(self.surface, True)
        canvas.connect("resize", lambda _, w, h: self.place(w, h))

    def place(self, width, height):
        for name, (x, y, w, h) in rectangles(self.items, width-56, height-36).items():
            button = self.buttons[name]
            button.set_size_request(w, h)
            self.surface.move(button, 28+x, 18+y)

    def populate(self, items, selected):
        if self.items != items:
            for button in self.buttons.values():
                self.surface.remove(button)
            self.items = items
            self.buttons.clear()
            first = None
            for screen in items:
                button = Gtk.ToggleButton()
                button.add_css_class("screen")
                if screen.primary:
                    button.add_css_class("primary")
                if first is None:
                    first = button
                else:
                    button.set_group(first)
                text = f"Pantalla {screen.number} · {screen.model} · {screen.port}"
                if screen.primary:
                    text += " · Principal"
                button.set_tooltip_text(text)
                button.update_property([Gtk.AccessibleProperty.LABEL], [text])
                badge = Gtk.Label(label=str(screen.number), halign=Gtk.Align.CENTER,
                                  valign=Gtk.Align.CENTER)
                badge.add_css_class("screen-number")
                button.set_child(badge)
                button.connect("toggled", self.toggled, screen.port)
                self.surface.put(button, 0, 0)
                self.buttons[screen.port] = button
            self.place(self.get_width(), self.get_height())
        if selected in self.buttons:
            self.buttons[selected].set_active(True)

    def toggled(self, button, name):
        if button.get_active():
            self.select(name)


def vbox(gap=0):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=gap)


def label(text, style):
    obj = Gtk.Label(label=text, xalign=0)
    obj.add_css_class(style)
    return obj


class MonitorCard(Gtk.Box):
    def __init__(self, window, target, screen, paired):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add_css_class("card")
        self.target = target
        self.paired = paired
        self.screen = screen
        title = "Master-G MGME2430" if target.dock else "Philips 247E9Q"
        subtitle = f"Pantalla {screen.number}  ·  {screen.port}"
        if screen.primary:
            subtitle += "  ·  Principal"
        self.window = window
        self.sliders = {}
        content = vbox(10)
        for side in ("top", "bottom", "start", "end"):
            getattr(content, "set_margin_" + side)(18)
        self.append(content)
        header = Gtk.Box(spacing=12)
        icon = Gtk.Image.new_from_icon_name("video-display-symbolic")
        icon.set_pixel_size(28)
        icon.add_css_class("accent")
        header.append(icon)
        heading = vbox(2)
        heading.set_hexpand(True)
        heading.append(label(title, "heading"))
        heading.append(label(subtitle, "dim-label"))
        header.append(heading)
        save = Gtk.Button(icon_name="document-save-symbolic", valign=Gtk.Align.CENTER)
        self.save_button = save
        save.set_visible(paired)
        save.set_tooltip_text("Guardar los dos valores verificados de esta salida")
        save.add_css_class("flat")
        save.connect("clicked", self.save)
        header.append(save)
        content.append(header)
        for code, name in FEATURES.items():
            line = Gtk.Box(spacing=12)
            caption = label(name.capitalize(), "body")
            caption.set_width_chars(9)
            line.append(caption)
            slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
            slider.set_draw_value(False)
            slider.set_digits(0)
            slider.set_hexpand(True)
            slider.set_size_request(150, 34)
            slider.update_property([Gtk.AccessibleProperty.LABEL], [f"Pantalla {screen.number}, {name}"])
            line.append(slider)
            number = label("", "heading")
            number.set_xalign(1)
            number.set_width_chars(5)
            line.append(number)
            self.sliders[code] = slider, number
            slider.connect("value-changed", self.adjust, code)
            content.append(line)
        self.favorite = Gtk.Button(halign=Gtk.Align.START)
        self.favorite.add_css_class("flat")
        self.favorite.add_css_class("accent")
        self.favorite.connect("clicked", self.use_favorite)
        content.append(self.favorite)
        self.update_favorite()

    def update_favorite(self):
        fav = self.window.preferences.get(control.port(self.target))
        self.favorite.set_visible(self.paired and bool(fav))
        if fav:
            self.favorite.set_label(f"Aplicar guardado  ·  Brillo {fav[0]}  ·  Contraste {fav[1]}")

    def save(self, _):
        if self.window.pending or self.window.reading is None:
            self.window.message("Espera a que se confirmen los ajustes.")
            return
        try:
            self.window.preferences = control.remember(self.target, self.window.reading.values)
        except (OSError, ValueError) as exc:
            self.window.message(f"No se pudo guardar. {exc}")
        else:
            self.update_favorite()
            self.window.message("Ajustes guardados para " + control.port(self.target))

    def use_favorite(self, _):
        values = self.window.preferences[control.port(self.target)]
        for code, value in zip(FEATURES, values):
            self.sliders[code][0].set_value(value)

    def adjust(self, slider, code):
        value = round(slider.get_value())
        self.sliders[code][1].set_text(f"{value} %")
        if self in self.window.cards:
            self.window.queue_change(self.target, code, value)

    def show_values(self, values):
        for code, (slider, number) in self.sliders.items():
            value = values[self.target, code]
            slider.set_value(value)
            number.set_text(f"{value} %")


class Panel(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Monitores", default_width=540, default_height=508)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ddcci")
        self.cancelled = Event()
        self.closed = self.sleeping = False
        self.awaiting_access = False
        self.last_usb = None
        self.updating = True
        self.timer = 0
        self.pending = {}
        self.reading = None
        self.cards = []
        self.selected = None
        self.css = Gtk.CssProvider()
        self.css.load_from_data(MAP_CSS)
        Gtk.StyleContext.add_provider_for_display(self.get_display(), self.css,
                                                   Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.subscriptions = []
        self.session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.subscribe(self.session, MUTTER, MUTTER_PATH, MUTTER, "MonitorsChanged", self.changed)
        system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        self.subscribe(system, LOGIN, "/org/freedesktop/login1", LOGIN + ".Manager",
                       "PrepareForSleep", self.sleep)
        self.devices = Gio.File.new_for_path("/dev").monitor_directory(
            Gio.FileMonitorFlags.NONE, None)
        self.devices.connect("changed", self.device_changed)
        self.connect("close-request", self.shutdown)
        self.overlay = Adw.ToastOverlay()
        self.set_content(self.overlay)
        layout = Adw.ToolbarView()
        self.overlay.set_child(layout)
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title="Monitores"))
        self.refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Volver a leer los valores físicos")
        self.refresh.connect("clicked", self.changed)
        header.pack_start(self.refresh)
        self.spinner = Gtk.Spinner()
        header.pack_end(self.spinner)
        layout.add_top_bar(header)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        layout.set_content(scroll)
        clamp = Adw.Clamp(maximum_size=584, tightening_threshold=480)
        scroll.set_child(clamp)
        area = vbox(16)
        area.set_margin_top(12)
        area.set_margin_bottom(20)
        area.set_margin_start(18)
        area.set_margin_end(18)
        clamp.set_child(area)
        self.status = label("Leyendo los monitores…", "dim-label")
        self.status.set_wrap(True)
        self.status.set_xalign(0.5)
        self.diagram = MonitorMap(self.choose)
        self.diagram.set_visible(False)
        area.append(self.diagram)
        self.group = vbox(16)
        area.append(self.group)
        self.notice = Adw.StatusPage(icon_name="video-display-symbolic", title="Buscando pantallas")
        area.append(self.notice)
        area.append(self.status)
        try:
            self.preferences = control.read_preferences()
        except (OSError, ValueError) as exc:
            self.preferences = {}
            self.message(f"No se pudieron cargar las preferencias. {exc}")
        self.changed()

    def subscribe(self, bus, sender, path, interface, signal, handler):
        token = bus.signal_subscribe(sender, interface, signal, path, None,
                                     Gio.DBusSignalFlags.NONE, handler)
        self.subscriptions.append((bus, token))

    def message(self, text):
        self.overlay.add_toast(Adw.Toast(title=text, timeout=4))

    def invalidate(self):
        self.updating = True
        self.cancelled.set()
        self.cancelled = Event()
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.pending.clear()
        self.group.set_sensitive(False)
        self.diagram.set_sensitive(False)

    def shutdown(self, *_):
        self.closed = True
        self.invalidate()
        self.devices.cancel()
        Gtk.StyleContext.remove_provider_for_display(self.get_display(), self.css)
        for bus, token in self.subscriptions:
            bus.signal_unsubscribe(token)
        self.pool.shutdown(wait=False, cancel_futures=True)
        return False

    def sleep(self, bus, sender, path, interface, name, args):
        self.sleeping = args.unpack()[0]
        self.changed()

    def device_changed(self, watcher, path, other, event):
        if self.closed or not path.get_basename().startswith("i2c-"):
            return
        if (event in (Gio.FileMonitorEvent.CREATED, Gio.FileMonitorEvent.DELETED) or
                (self.awaiting_access and event == Gio.FileMonitorEvent.ATTRIBUTE_CHANGED)):
            self.trace("Evento de nodo", path.get_basename(), event.value_nick)
            self.changed()

    def trace(self, *args):
        if self.get_application().observing:
            print(*args, flush=True)

    def changed(self, *_):
        if self.closed:
            return
        if _ and _[0] == self.session:
            self.trace("Mutter · MonitorsChanged")
        self.invalidate()
        self.reading = None
        self.group.set_visible(False)
        self.notice.set_visible(True)
        self.notice.set_title("Esperando pantallas")
        self.notice.set_description("Buscando monitores conectados en GNOME.")
        self.refresh.set_sensitive(not self.sleeping)
        self.spinner.set_spinning(not self.sleeping)
        self.status.set_text("En pausa" if self.sleeping else "Buscando pantallas…")
        if not self.sleeping:
            self.timer = GLib.timeout_add(700, self.dispatch, 0)

    def queue_change(self, target, code, value):
        if (self.closed or self.sleeping or self.updating or self.reading is None
                or control.port(target) != self.selected
                or not self.group.get_sensitive() or (target, code) not in self.reading.values):
            return
        self.diagram.set_sensitive(False)
        self.pending[target, code] = value
        self.status.set_text("Ajuste pendiente de confirmación")
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(450, self.dispatch, 0)

    def dispatch(self, attempt):
        self.timer = 0
        if self.closed or self.sleeping:
            return GLib.SOURCE_REMOVE
        self.group.set_sensitive(False)
        self.diagram.set_sensitive(False)
        self.refresh.set_sensitive(False)
        self.spinner.start()
        changes, self.pending = self.pending, {}
        self.status.set_text("Aplicando y verificando…" if changes else "Leyendo valores físicos…")
        token, before = self.cancelled, self.reading
        previous = self.diagram.items
        attempts = self.get_application().attempts

        def work():
            if token.is_set():
                return None
            if changes and current(self.session) != previous:
                raise ValueError("La disposición de GNOME cambió")
            reading = control.apply(before, changes, token, attempts) if changes else control.load()
            return reading, current(self.session)

        future = self.pool.submit(work)
        future.add_done_callback(lambda job: GLib.idle_add(self.finish, job, token, attempt, bool(changes)))
        return GLib.SOURCE_REMOVE

    def finish(self, job, token, attempt, writing):
        if self.closed or token.is_set():
            return
        self.spinner.stop()
        self.refresh.set_sensitive(True)
        try:
            reading, items = job.result()
            if not items:
                raise NoDisplay("Sin pantallas activas")
        except (ValueError, OSError, GLib.Error) as exc:
            self.trace("Pendiente", str(exc))
            self.group.set_visible(False)
            self.notice.set_visible(True)
            self.notice.set_title("Sin lectura confirmada")
            self.notice.set_description("Al recuperar la conexión se leerán los valores. También puedes pulsar actualizar.")
            self.diagram.set_visible(False)
            self.reading = None
            if writing:
                self.message("Cambio sin confirmar. Se volverán a leer los valores.")
            self.awaiting_access = isinstance(exc, PermissionError)
            if isinstance(exc, NoDisplay):
                self.notice.set_title("Esperando pantallas")
                self.notice.set_description("Buscando monitores conectados en GNOME.")
                self.status.set_text("Sin salidas activas compatibles")
                return
            if self.awaiting_access:
                self.status.set_text("Sin acceso DDC/CI. Revisa los permisos de sesión.")
            else:
                self.status.set_text(f"No se pudo confirmar el estado. {exc}")
            if attempt < len(RETRY_MS):
                # Only repeat reads. A Set VCP is never retried.
                self.timer = GLib.timeout_add(RETRY_MS[attempt], self.dispatch, attempt + 1)
            return
        self.awaiting_access = False
        self.updating = True
        available = {control.port(t): t for t in reading.targets if (t, 16) in reading.values}
        count_dock = sum(bool(t.dock) for t in reading.targets)
        if (self.reading is None or self.reading.targets != reading.targets or
                items != self.diagram.items or set(available) != {c.screen.port for c in self.cards}):
            for card in self.cards:
                self.group.remove(card)
            self.cards = []
            for screen in items:
                target = available.get(screen.port)
                if target is not None:
                    card = MonitorCard(self, target, screen, not target.dock or count_dock == 2)
                    self.cards.append(card)
                    self.group.append(card)
        self.reading = reading
        for card in self.cards:
            card.show_values(reading.values)
        if self.selected not in {s.port for s in items}:
            primary = next((s.port for s in items if s.primary and s.port in available), None)
            self.selected = primary or next((s.port for s in items if s.port in available), items[0].port)
        self.diagram.populate(items, self.selected)
        self.diagram.set_visible(True)
        self.diagram.set_sensitive(True)
        self.group.set_sensitive(True)
        self.updating = False
        self.choose(self.selected)
        self.awaiting_access = any(isinstance(e, PermissionError) for e in reading.errors.values())
        if reading.errors and attempt < len(RETRY_MS):
            self.timer = GLib.timeout_add(RETRY_MS[attempt], self.dispatch, attempt + 1)
        usb = next((t.usb for t in reading.targets if t.dock), None)
        if usb:
            if self.last_usb is None:
                self.trace("USB · primera lectura válida")
            elif usb != self.last_usb:
                self.trace("USB · nueva enumeración con lectura válida")
            else:
                self.trace("USB · misma enumeración")
            self.last_usb = usb
        for card in self.cards:
            self.trace(card.screen.number, card.target.connector.name,
                       card.target.node, [reading.values[card.target, c] for c in FEATURES])
        if self.get_application().diagnostic:
            GLib.timeout_add(800, self.ui_check)

    def choose(self, name):
        if self.updating or not self.reading or self.pending:
            return
        self.selected = name
        found = False
        for card in self.cards:
            active = card.screen.port == name
            card.set_visible(active)
            found |= active
        self.group.set_visible(found)
        self.notice.set_visible(not found)
        if not found:
            self.notice.set_title("Controles no disponibles")
            self.notice.set_description(str(self.reading.errors.get(name, "Esta salida no tiene un monitor DDC/CI compatible.")))
        self.status.set_text("Valores físicos confirmados" if found else "Selecciona otra pantalla o vuelve a leer.")

    def ui_check(self):
        if self.closed or not self.reading:
            return False
        good = self.get_mapped() and len(self.cards) == len(self.reading.targets) > 0
        selected = self.selected
        for card in self.cards:
            button = self.diagram.buttons[card.screen.port]
            button.set_active(True)
            values = [round(s.get_value()) for s, _ in card.sliders.values()]
            print(card.screen.number, card.screen.port, "GTK", values, "selección", self.selected,
                  "mapa", button.get_width(), button.get_height(), "activo", card.is_sensitive(),
                  "guardado", self.preferences.get(card.screen.port))
            good &= (self.selected == card.screen.port and card.get_visible() and card.is_sensitive()
                     and button.get_width() > 0 and sum(c.get_visible() for c in self.cards) == 1
                     and not self.pending and values == [self.reading.values[card.target, c] for c in FEATURES])
        self.diagram.buttons[selected].set_active(True)
        print("Sesión", self.get_display().__class__.__name__, "UID", os.geteuid(), flush=True)
        self.get_application().verified = good
        self.close()
        return False


class Monitors(Adw.Application):
    def __init__(self, diagnostic, observing=False, attempts=None):
        super().__init__(application_id="local.startech.Monitores" + (".Check" if diagnostic else ""))
        self.diagnostic = diagnostic
        self.observing = observing
        self.attempts = attempts
        self.verified = False

    def do_activate(self):
        window = self.get_active_window()
        if window is None:
            window = Panel(self)
            if self.diagnostic:
                GLib.timeout_add_seconds(18, self.expire)
        window.present()

    def expire(self):
        if self.get_active_window():
            self.get_active_window().close()
        return False


if __name__ == "__main__":
    diagnostic = sys.argv[1:] == ["--comprobar"]
    observing = sys.argv[1:] == ["--observar"]
    app = Monitors(diagnostic, observing)
    rc = app.run(sys.argv[:1] if diagnostic or observing else sys.argv)
    sys.exit(1 if diagnostic and not app.verified else rc)
