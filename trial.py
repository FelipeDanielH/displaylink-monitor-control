"""Opt-in physical test. One connector, two separate changes and a checked rollback."""

import argparse
from pathlib import Path
import select
import sys
import time

sys.path.append(str(Path(__file__).resolve().parent))
from monitor import FEATURES, check, discover, get_value, sample, set_checked


BASE = {0x10: 100, 0x12: 50}
TEST = {0x10: 85, 0x12: 55}


def stable_value(target, code):
    previous = None
    for _ in range(4):
        current = get_value(target, code)
        if current == previous:
            return current
        previous = current
        time.sleep(0.25)
    raise ValueError("valor inestable, comprobar el OSD antes de restaurar")


def report(state):
    for target, code in state:
        if code == 0x10:
            print(f"{target.connector.name} · brillo {state[target, 0x10]} · "
                  f"contraste {state[target, 0x12]}", flush=True)


def run(targets, selected, wait, changes=TEST):
    baseline = sample(targets)
    report(baseline)
    check(selected in targets and len(targets) == 2, "destino inválido")
    check(baseline == {(t, c): BASE[c] for t in targets for c in FEATURES},
          "la base ya no es 100/50 en ambos monitores, prueba cancelada")
    expected = baseline.copy()
    attempted = {}
    try:
        for code, value in changes.items():
            print(f"{selected.connector.name} · {FEATURES[code]} → {value}", flush=True)
            set_checked(selected, code, BASE[code], value, attempts=attempted)
            expected[selected, code] = value
            actual = sample(targets)
            report(actual)
            check(actual == expected, "algún valor no coincide, se interrumpe la prueba")
        wait()
    finally:
        errors = []
        print("Restaurando el monitor elegido…", flush=True)
        for _, code in reversed(attempted):
            try:
                current = stable_value(selected, code)
                if current == (changes[code], 100):
                    set_checked(selected, code, changes[code], BASE[code])
                elif current != (BASE[code], 100):
                    errors.append(f"{FEATURES[code]} cambió externamente, conservar {current}")
            except (OSError, ValueError) as exc:
                errors.append(f"{FEATURES[code]}: {exc}")
        if errors:
            raise ValueError("Restauración sin confirmar. Revisar OSD 100/50. " + " · ".join(errors))
        final = sample(targets)
        report(final)
        check(final == baseline, "restauración parcial, revisar ambos OSD con la base 100/50")
        print("Restauración VCP verificada en ambos monitores.", flush=True)


def observe():
    print("Comprueba los dos OSD. Intro restaura ahora. Límite de 90 segundos.", flush=True)
    if sys.stdin.isatty():
        if select.select([sys.stdin], [], [], 90)[0]:
            sys.stdin.readline()
    else:
        time.sleep(90)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--probar-y-restaurar", metavar="CONECTOR")
    mode.add_argument("--comparar-brillo-25", action="store_true")
    args = parser.parse_args()
    targets = discover()
    if args.comparar_brillo_25:
        for i, item in enumerate(targets):
            if i:
                time.sleep(4)
            run(targets, item, lambda: time.sleep(25), {0x10: 25})
        return
    chosen = [t for t in targets if t.connector.name == args.probar_y_restaurar]
    check(len(chosen) == 1, "especifica un conector detectado en monitor.py list")
    run(targets, chosen[0], observe)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"Detenido: {error}")
    except KeyboardInterrupt:
        sys.exit("Prueba interrumpida. Verifica la confirmación de restauración y el OSD.")
