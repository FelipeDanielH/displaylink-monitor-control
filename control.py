"""Estado y validación comunes a la aplicación, sin dependencias gráficas."""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from monitor import FEATURES, check, desktop_targets as discover, sample, set_checked


PROJECT = Path(__file__).resolve().parent
if PROJECT == Path("/usr/lib/displaylink-monitor-control"):
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    PREFERENCES = config / "displaylink-monitor-control" / "preferences.json"
else:
    PREFERENCES = PROJECT / f".preferencias-{os.getuid()}.json"


def port(target):
    return target.connector.name.partition("-")[2].replace("HDMI-A-", "HDMI-")


def read_preferences(path=PREFERENCES):
    if not path.exists():
        return {}
    check(not path.is_symlink() and path.is_file() and path.stat().st_size < 4096,
          "archivo de preferencias inesperado")
    data = json.loads(path.read_text(encoding="utf-8"))
    check(isinstance(data, dict), "preferencias inválidas")
    for name, values in data.items():
        check((name == "HDMI-1" or (name.startswith("DVI-I-") and name[6:].isdigit())) and
              isinstance(values, list) and len(values) == 2 and
              all(type(v) is int and 0 <= v <= 100 for v in values),
              "preferencia de monitor inválida")
    return data


def remember(target, state, path=PREFERENCES):
    data = read_preferences(path)
    data[port(target)] = [state[target, c] for c in FEATURES]
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                            prefix=".preferencias-", delete=False) as tmp:
        json.dump(data, tmp, indent=2)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)
    return read_preferences(path)


@dataclass
class Reading:
    targets: list
    values: dict
    errors: dict = field(default_factory=dict)


def load():
    targets = discover(allow_single=True)
    values, errors = {}, {}
    for target in targets:
        try:
            values.update(sample([target]))
        except (ValueError, OSError) as exc:
            errors[port(target)] = exc
    if not values:
        raise next(iter(errors.values()))
    check(discover(allow_single=True) == targets, "el dock cambió durante la lectura")
    return Reading(targets, values, errors)


def apply(before, changes, cancelled, attempts=None):
    """Recheck target identity and current values. Never send speculative retries."""
    check(isinstance(before, Reading), "falta una lectura válida de las pantallas")
    check(changes and set(changes) <= set(before.values), "destinos no válidos")
    check(len({target for target, _ in changes}) == 1, "elige una pantalla a la vez")
    check(all(type(v) is int and 0 <= v <= 100 for v in changes.values()),
          "valor no válido")
    expected = before.values.copy()
    for (target, code), value in changes.items():
        check(not cancelled.is_set() and discover(allow_single=True) == before.targets,
              "ha cambiado la conexión")
        old = expected[target, code]
        if old != value:
            set_checked(target, code, old, value, cancelled, attempts)
            expected[target, code] = value
    result = load()
    check(result.targets == before.targets and result.values == expected,
          "la relectura no coincide con los ajustes, vuelve a leer ambas pantallas")
    return result
