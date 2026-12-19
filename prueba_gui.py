"""Ejercicio opcional de GTK sobre hardware real. Modifica y restaura valores."""

import argparse
from pathlib import Path
import sys
import time

sys.path.append(str(Path(__file__).resolve().parent))
from monitores import GLib, Monitors
from control import load, port, read_preferences
from monitor import check, set_checked
from trial import BASE, TEST, stable_value


def steps(window, initial):
    expected = initial.values.copy()
    for card in [c for c in window.cards if c.target.dock]:
        target = card.target
        check(window.reading == initial, "se requiere la base 100/50")
        window.diagram.buttons[port(target)].set_active(True)
        card.save_button.emit("clicked")
        check(read_preferences().get(port(target)) == [100, 50], "no se guardó el perfil")
        for code, value in TEST.items():
            card.sliders[code][0].set_value(value)
            expected[target, code] = value
            yield expected.copy()
        card.favorite.emit("clicked")
        expected = initial.values.copy()
        yield expected.copy()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--ensayo-fisico-85-55", required=True, action="store_true")
    cli.parse_args()
    initial = load()
    check(sum(bool(t.dock) for t in initial.targets) == 2 and not initial.errors,
          "el ensayo de pares requiere ambas pantallas activas y lecturas válidas")
    check(all(v == BASE[c] for (t, c), v in initial.values.items() if t.dock),
          "base de los Master-G distinta a 100/50")
    check(all(v == [100, 50] for p,v in read_preferences().items() if p.startswith("DVI-I-")),
          "hay preferencias personales del dock")
    attempts = {}
    app = Monitors(False, attempts=attempts)
    stop = time.monotonic() + 40
    finished = False
    sequence = None
    expected = initial.values
    window = None

    def advance():
        nonlocal sequence, expected, finished, window
        window = app.get_active_window()
        try:
            check(window and time.monotonic() < stop, "fallo o demora de la interfaz")
            if not window.group.get_sensitive() or window.timer or not window.reading:
                return True
            check(window.reading.targets == initial.targets and len(window.cards) == len(initial.targets),
                  "cambio de topología")
            check(window.reading.values == expected, "relectura inesperada")
            for card in window.cards:
                displayed = [round(card.sliders[c][0].get_value()) for c in BASE]
                check(displayed == [expected[card.target, c] for c in BASE], "valor gráfico distinto")
                print(port(card.target), displayed, end="  ", flush=True)
            print("VCP y GTK coinciden", flush=True)
            if sequence is None:
                sequence = steps(window, initial)
            expected = next(sequence)
            return True
        except StopIteration:
            finished = True
        except Exception as exc:
            print("Interrumpido", exc, file=sys.stderr)
        if window:
            window.close()
        return False

    GLib.timeout_add(200, advance)
    try:
        app.run([sys.argv[0]])
    finally:
        if window:
            window.pool.shutdown(wait=True, cancel_futures=True)
        if not finished:
            for (active, code), value in reversed(attempts.items()):
                if (active in initial.targets and value == TEST[code]
                        and stable_value(active, code) == (value, 100)):
                    set_checked(active, code, value, BASE[code])
        check(load() == initial, "comprobar inmediatamente la restauración en ambos OSD")
    check(finished, "ensayo incompleto")
    print("Lectura final independiente de GTK verificada en 100/50 en los dos destinos.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(f"Detenido: {exc}")
