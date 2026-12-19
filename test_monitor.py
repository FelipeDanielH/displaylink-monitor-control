"""Offline regression tests. These do not open I2C and cannot certify hardware."""

import ctypes as ct
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

import control
import monitor as m
import trial


class Protocol(unittest.TestCase):
    def test_felipe_get_captures(self):
        for code, raw, value in [(16, "6e880200100000640064a4", 100),
                                 (18, "6e880200120000640032f0", 50)]:
            self.assertEqual(m.parse_reply(code, bytes.fromhex(raw)), (value, 100))

    def test_set_packets(self):
        for code, value, raw in [(16, 85, "518403100055fd"), (18, 55, "5184031200379d"),
                                 (16, 100, "518403100064cc"), (18, 50, "51840312003298")]:
            self.assertEqual(m.set_packet(code, value), bytes.fromhex(raw))
        for code, value in ((16, -1), (18, 101), (16, True), (18, 1.2), (0xd6, 1)):
            with self.assertRaises(ValueError):
                m.set_packet(code, value)

    def test_stale_value_no_write(self):
        with patch.object(m, "get_value", return_value=(50, 100)), patch.object(m, "opened") as op:
            with self.assertRaises(ValueError):
                m.set_checked(None, 16, 100, 85)
            op.assert_not_called()

    def test_get(self):
        self.assertEqual(m.get_packet(0x10), bytes.fromhex("51 82 01 10 ac"))
        self.assertEqual(m.get_packet(0x12), bytes.fromhex("51 82 01 12 ae"))
        with self.assertRaises(ValueError):
            m.get_packet(0xd6)

    def test_decode(self):
        for code, raw, current in [
            (0x10, "6e 88 02 00 10 00 00 64 00 32 f2", 50),
            (0x12, "6e 88 02 00 12 00 00 64 00 34 f6", 52),
        ]:
            self.assertEqual(m.parse_reply(code, bytes.fromhex(raw)), (current, 100))

    def test_reject(self):
        for raw in [
            "", "6e 88 02 00 10 00 00 64 00 32", "6e 88 02 00 10 00 00 64 00 32 f3",
            "6e 88 02 00 10 00 00 64 00 65 a5", "6e 88 02 00 12 00 00 64 00 34 f6",
            "00 " * 11, "ff " * 11, "6e 80 be " + "00 " * 8,
            "6e 88 02 00 10 01 00 64 00 32 f3",
        ]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                m.parse_reply(0x10, bytes.fromhex(raw))
        with self.assertRaisesRegex(ValueError, "no soportado"):
            m.parse_reply(0x12, bytes.fromhex("6e 88 02 01 12 00 00 00 00 00 a7"))

    def test_ioctl_arguments(self):
        def check_msg(fd, operation, request, mutate):
            self.assertEqual((fd, operation, mutate, request.nmsgs), (23, 0x0707, True, 1))
            message = request.msgs[0]
            self.assertEqual(message.addr, 0x37)
            expected = bytes(11) if message.flags == 1 else bytes.fromhex("51 82 01 10 ac")
            self.assertEqual(ct.string_at(message.buf, message.length), expected)
            return 1
        with patch.object(m.fcntl, "ioctl", side_effect=check_msg):
            m.exchange(23, m.get_packet(16))
            m.exchange(23)
        with patch.object(m.fcntl, "ioctl", return_value=0):
            with self.assertRaises(ValueError):
                m.exchange(23)


class Identification(unittest.TestCase):
    def test_descriptors(self):
        self.assertEqual(m.firmware(bytes([2, 5, 16, 64, 12, 3, 37, 0, 0, 0]) + b"EllaDock"),
                         "EllaDock 12.3.37")
        self.assertEqual(m.firmware(bytes([2, 64])), "no identificado")
        for data in (b"\x00", b"\x01", b"\x10\x40"):
            with self.assertRaises(ValueError):
                m.firmware(data)

    def test_edid(self):
        edid = bytearray(128)
        edid[:12] = bytes.fromhex("00 ff ff ff ff ff ff 00 36 47 11 24")
        edid[54:72] = bytes.fromhex("00 00 00 fc 00") + b"MGME2430\n    "
        edid[-1] = -sum(edid[:-1]) % 256
        m.validate_edid(edid)
        for index in (0, 8, 59, 126):
            copy = edid.copy()
            copy[index] ^= 1
            copy[-1] = -sum(copy[:-1]) % 256
            with self.assertRaises(ValueError):
                m.validate_edid(copy)
        edid[-1] ^= 1
        with self.assertRaises(ValueError):
            m.validate_edid(edid)


class Rollback(unittest.TestCase):
    def test_external_change_before_first_write(self):
        targets = [m.Target(Path(name), None, None, 0, (), ()) for name in ("A", "B")]
        baseline = {(t, c): trial.BASE[c] for t in targets for c in trial.BASE}
        other = baseline | {(targets[0], 16): 85}
        with patch.object(trial, "sample", side_effect=[baseline, other]), \
             patch.object(m, "get_value", return_value=(85, 100)), \
             patch.object(trial, "stable_value") as rollback_read, \
             patch.object(m, "exchange") as tx, patch("builtins.print"):
            with self.assertRaises(ValueError):
                trial.run(targets, targets[0], lambda: None)
            rollback_read.assert_not_called()
            tx.assert_not_called()

    def test_record_only_after_preconditions(self):
        attempts = {}
        cancelled = Event()
        cancelled.set()
        with patch.object(m, "opened"), patch.object(m, "get_value", return_value=(100, 100)), \
             patch.object(m, "exchange", side_effect=OSError("I2C")) as tx:
            with self.assertRaises(ValueError):
                m.set_checked("A", 16, 100, 85, cancelled, attempts)
            tx.assert_not_called()
            self.assertEqual(attempts, {})
            with self.assertRaises(OSError):
                m.set_checked("A", 16, 100, 85, attempts=attempts)
            tx.assert_called_once()
            self.assertEqual(attempts, {("A", 16): 85})

    @patch.object(trial.time, "sleep")
    def test_isolated_read(self, _):
        with patch.object(trial, "get_value", side_effect=[(45, 100), (85, 100), (85, 100)]):
            self.assertEqual(trial.stable_value(None, 16), (85, 100))
        with patch.object(trial, "get_value", side_effect=[(45, 100), (85, 100)] * 2):
            with self.assertRaises(ValueError):
                trial.stable_value(None, 16)

    def test_interrupted(self):
        targets = [m.Target(Path(name), None, None, 0, (), ()) for name in ("A", "B")]
        state = {(t, c): trial.BASE[c] for t in targets for c in trial.BASE}
        calls = []

        def change(t, c, old, value, attempts=None):
            self.assertEqual(state[t, c], old)
            self.assertEqual(t, targets[0])
            if attempts is not None:
                attempts[t, c] = value
            calls.append((c, value))
            state[t, c] = value

        def interrupt():
            raise KeyboardInterrupt()

        with patch.object(trial, "sample", side_effect=lambda _: state.copy()), \
             patch.object(trial, "set_checked", side_effect=change), \
             patch.object(trial, "get_value", side_effect=lambda t, c: (state[t, c], 100)), \
             patch("builtins.print"):
            with self.assertRaises(KeyboardInterrupt):
                trial.run(targets, targets[0], interrupt)
            self.assertEqual(calls, [(16, 85), (18, 55), (18, 50), (16, 100)])
            state[targets[1], 16] = 98
            with self.assertRaises(ValueError):
                trial.run(targets, targets[0], interrupt)
            self.assertEqual(len(calls), 4)


class Desktop(unittest.TestCase):
    def setUp(self):
        self.targets = [m.Target(Path(f"card{n}-DVI-I-{n-1}"), None, None, 0, (), (123, 2, 4))
                        for n in (2, 3)]
        self.reading = control.Reading(self.targets, {(t, c): trial.BASE[c]
                                                       for t in self.targets for c in m.FEATURES})

    def test_single_screen_changes_and_pair_arrives(self):
        single = self.targets[:1]
        key = single[0], 16
        before = control.Reading(single, {key: 100, (single[0], 18): 50})
        after = control.Reading(single, before.values | {key: 85})
        with patch.object(control, "set_checked") as send, \
             patch.object(control, "discover", return_value=single) as scan, \
             patch.object(control, "load", return_value=after):
            self.assertEqual(control.apply(before, {key: 85}, Event()), after)
            scan.assert_called_once_with(allow_single=True)
            send.assert_called_once()
            scan.return_value = self.targets
            with self.assertRaises(ValueError):
                control.apply(before, {key: 85}, Event())
            send.assert_called_once()

    def test_cancelled_and_reconnected(self):
        changes = {(self.targets[0], 16): 80}
        cancelled = Event()
        with patch.object(control, "set_checked") as send, \
             patch.object(control, "discover", return_value=list(reversed(self.targets))):
            with self.assertRaises(ValueError):
                control.apply(self.reading, changes, cancelled)
            cancelled.set()
            with self.assertRaises(ValueError):
                control.apply(self.reading, changes, cancelled)
            send.assert_not_called()

    def test_orphaned_change(self):
        with self.assertRaisesRegex(ValueError, "lectura válida"):
            control.apply(None, {(self.targets[0], 16): 80}, Event())

    def test_new_usb_attachment_same_drm_and_i2c_numbers(self):
        from dataclasses import replace
        new_targets = [replace(t, usb=(123, 2, 8)) for t in self.targets]
        with patch.object(control, "discover", return_value=new_targets), \
             patch.object(control, "set_checked") as send:
            with self.assertRaisesRegex(ValueError, "conexión"):
                control.apply(self.reading, {(self.targets[0], 16): 80}, Event())
            send.assert_not_called()

    def test_late_slider_event_leaves_rescan_intact(self):
        from monitores import Panel
        from types import SimpleNamespace
        panel = SimpleNamespace(closed=False, sleeping=False, updating=True, reading=None,
                                pending={}, timer=519)
        Panel.queue_change(panel, self.targets[0], 16, 30)
        self.assertEqual((panel.timer, panel.pending), (519, {}))

    def test_late_permission_event(self):
        from monitores import Gio, Panel
        from unittest.mock import Mock
        panel = Mock(closed=False, awaiting_access=False)
        path = Gio.File.new_for_path("/dev/i2c-13")
        attr = Gio.FileMonitorEvent.ATTRIBUTE_CHANGED
        Panel.device_changed(panel, None, path, None, attr)
        panel.awaiting_access = True
        Panel.device_changed(panel, None, Gio.File.new_for_path("/dev/null"), None, attr)
        panel.changed.assert_not_called()
        Panel.device_changed(panel, None, path, None, attr)
        panel.changed.assert_called_once()

    def test_readback_other_display(self):
        changes = {(self.targets[0], 16): 80}
        actual = self.reading.values | changes | {(self.targets[1], 16): 80}
        with patch.object(control, "set_checked") as send, \
             patch.object(control, "discover", return_value=self.targets), \
             patch.object(control, "load", return_value=control.Reading(self.targets, actual)):
            with self.assertRaisesRegex(ValueError, "relectura"):
                control.apply(self.reading, changes, Event())
            send.assert_called_once()

    def test_preferences(self):
        path = Path("unused.json")
        with patch.object(Path, "exists", return_value=True), \
             patch.object(Path, "is_symlink", return_value=False), \
             patch.object(Path, "is_file", return_value=True), \
             patch.object(Path, "stat") as stat, patch.object(Path, "read_text") as read:
            stat.return_value.st_size = 70
            read.return_value = '{"DVI-I-1":[100,50],"DVI-I-2":[85,55]}'
            self.assertEqual(control.read_preferences(path)[control.port(self.targets[1])], [85, 55])
            read.return_value = '{"HDMI-1":[10,10]}'
            self.assertEqual(control.read_preferences(path)["HDMI-1"], [10,10])
            for bad in ('{"DVI-I-1":[-1,0]}', '{"HDMI-2":[10,10]}', '{"DVI-I-2":[false,5]}'):
                read.return_value = bad
                with self.assertRaises(ValueError):
                    control.read_preferences(path)


class Layout(unittest.TestCase):
    def test_reordered_monitors(self):
        import layout
        specs = [(p, "MRG", p, "") for p in ("HDMI-1", "DVI-I-2", "DVI-I-1")]
        modes = [("mode", 1920, 1080, 60, 1, [1], {"is-current": True})]
        outputs = [(s, modes, {}) for s in specs]
        logical = [(x, 0, 1, 0, i == 0, [s], {}) for i,(s,x) in
                   enumerate(zip(specs,[1920,3840,0]))]
        items = layout.screens((1, outputs, logical, {"layout-mode": 1}), True)
        self.assertEqual([s.number for s in items], [3,1,2])
        rect = layout.rectangles(items, 450, 110)
        self.assertLess(rect["DVI-I-1"][0], rect["HDMI-1"][0])
        self.assertLess(rect["HDMI-1"][0], rect["DVI-I-2"][0])


if __name__ == "__main__":
    unittest.main()
