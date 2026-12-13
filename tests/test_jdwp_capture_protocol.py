"""JDWP protocol regressions using specification-shaped bytes, no SNAP launch.

Set JDWP_CAPTURE_MODULE to run these same tests against an earlier copy.
"""
from pathlib import Path
import importlib.util
import json
import os
import socket
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

PATH = Path(os.environ.get(
    "JDWP_CAPTURE_MODULE",
    str(Path(__file__).resolve().parents[1] / "validation/p0820_aug2024_esd_replay/capture_snap_average_jdwp.py"),
))
spec = importlib.util.spec_from_file_location("capture_under_test", PATH)
mod = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(mod)


class FragmentSocket:
    def __init__(self, fragments):
        self.fragments = list(fragments)

    def settimeout(self, seconds):
        pass

    def recv(self, length):
        if not self.fragments:
            return b""
        item = self.fragments.pop(0)
        if isinstance(item, Exception):
            raise item
        if len(item) > length:
            self.fragments.insert(0, item[length:])
        return item[:length]


class JDWPWireFormatTests(unittest.TestCase):
    def test_arrayregion_count_is_consumed(self):
        client = mod.JDWP(None)
        expected = np.array([0.4, -1.2, 4000.0])
        reply = b"D" + struct.pack(">i", 3) + expected.astype(">f8").tobytes()
        with patch.object(client, "array_length", return_value=3), patch.object(client, "command", return_value=reply):
            actual = client.double_array(17)
        np.testing.assert_array_equal(actual, expected)

    def test_arrayregion_count_mismatch_is_rejected(self):
        client = mod.JDWP(None)
        reply = b"D" + struct.pack(">i", 2) + struct.pack(">ddd", 0.4, -1.2, 4000.0)
        with patch.object(client, "array_length", return_value=3), patch.object(client, "command", return_value=reply):
            with self.assertRaisesRegex(RuntimeError, "array length mismatch"):
                client.double_array(17)

    def test_object_field_count_is_consumed(self):
        client = mod.JDWP(None)
        reply = struct.pack(">i", 2) + b"D" + struct.pack(">d", 0.002) + b"I" + struct.pack(">i", 648)
        fields = [{"id": 11, "name": "dt"}, {"id": 12, "name": "height"}]
        with patch.object(client, "command", return_value=reply):
            actual = client.object_values(17, fields)
        self.assertEqual(actual, {"dt": 0.002, "height": 648})

    def test_object_field_count_mismatch_is_rejected(self):
        client = mod.JDWP(None)
        reply = struct.pack(">i", 0)
        with patch.object(client, "command", return_value=reply):
            with self.assertRaisesRegex(RuntimeError, "field count mismatch"):
                client.object_values(17, [{"id": 11, "name": "dt"}])

    def test_array_allocation_reply_is_tagged(self):
        client = mod.JDWP(None)
        target_id = 0x0102030405060708

        def command(command_set, command, payload):
            if (command_set, command) == (4, 1):
                return b"[" + mod.pack_id(target_id)
            self.assertEqual((command_set, command), (13, 3))
            self.assertEqual(int.from_bytes(payload[:8], "big"), target_id)
            self.assertEqual(struct.unpack(">ii", payload[8:16]), (0, 2))
            self.assertEqual(struct.unpack(">dd", payload[16:]), (0.4, 1.2))
            return b""

        with patch.object(client, "command", side_effect=command):
            self.assertEqual(client.new_double_array(42, [0.4, 1.2]), target_id)

    def invoke(self, reply, check_payload=False):
        client = mod.JDWP(None)

        def command(command_set, command, payload):
            self.assertEqual((command_set, command), (9, 6))
            if check_payload:
                c = mod.Cursor(payload)
                identifiers = [int.from_bytes(c.take(8), "big") for _ in range(4)]
                self.assertEqual(identifiers, [11, 12, 13, 14])
                self.assertEqual(c.i4(), 3)
                self.assertEqual([mod.read_tagged(c) for _ in range(3)], [("[", 21), ("[", 22), ("[", 23)])
                self.assertEqual(c.i4(), 1)
                self.assertEqual(c.pos, len(c.data))
            return reply

        with patch.object(client, "array_type", return_value=42), patch.object(client, "new_double_array", side_effect=[21, 22, 23]), patch.object(client, "reference_type", return_value=13), patch.object(client, "command", side_effect=command):
            return client.invoke_average(11, 12, 14, ([0.4], [1.0], [4000.0]))

    def test_invoke_request_includes_class_id(self):
        reply = b"D" + struct.pack(">d", 0.007) + b"L" + mod.pack_id(0)
        self.assertEqual(self.invoke(reply, check_payload=True), 0.007)

    def test_invoke_null_exception_is_tagged(self):
        reply = b"D" + struct.pack(">d", 0.007) + b"L" + mod.pack_id(0)
        self.assertEqual(self.invoke(reply), 0.007)

    def test_invoke_nonnull_exception_is_rejected(self):
        reply = b"D" + struct.pack(">d", 0.0) + b"L" + mod.pack_id(99)
        with self.assertRaisesRegex(RuntimeError, "threw a Java exception"):
            self.invoke(reply)

    def test_method_exit_request_is_limited_to_selected_thread(self):
        client = mod.JDWP(None)
        with patch.object(client, "command", return_value=struct.pack(">I", 123)) as command:
            self.assertEqual(client.set_method_exit(13, 12), 123)
        command_set, command_id, payload = command.call_args.args
        self.assertEqual((command_set, command_id), (15, 1))
        c = mod.Cursor(payload)
        self.assertEqual((c.u1(), c.u1(), c.i4()), (42, 2, 2))
        self.assertEqual((c.u1(), int.from_bytes(c.take(8), "big")), (4, 13))
        self.assertEqual((c.u1(), int.from_bytes(c.take(8), "big")), (3, 12))
        self.assertEqual(c.pos, len(c.data))

    def test_capture_works_when_only_signature_parameters_are_available(self):
        class WithoutDebugLocals:
            def frames(self, thread_id, count):
                return [{"id": 77, "method_id": 14}, {"id": 88, "method_id": 15}]

            def frame_values(self, thread_id, frame_id, slots):
                allowed = {0, 1, 2, 3} if frame_id == 77 else {1, 2, 3, 4, 5, 6, 7, 8, 10}
                if any(slot not in allowed for slot, _ in slots):
                    raise RuntimeError("ABSENT_INFORMATION for compiler locals")
                return {slot: (tag, 100 + slot) for slot, tag in slots}

        average, caller = mod.read_average_call_parameters(WithoutDebugLocals(), 12, 14, 15)
        self.assertEqual(average[1], ("[", 101))
        self.assertEqual(caller[4], ("I", 104))

    def test_operator_dt_does_not_depend_on_synthetic_calls(self):
        client = mod.JDWP(None)
        fields = [{"id": 31, "name": "azimuthTimeInterval", "signature": "D", "modifiers": 0}]
        with patch.object(client, "fields", return_value=fields), patch.object(client, "object_values", return_value={"azimuthTimeInterval": 0.002}):
            self.assertEqual(mod.read_operator_dt(client, 11, 13), 0.002)

    def check_timeout_fragment(self, split):
        payload = bytes([0]) + struct.pack(">I", 1) + bytes([99]) + struct.pack(">I", 0)
        packet = struct.pack(">IIBBB", 11 + len(payload), 7, 0, 64, 100) + payload
        client = mod.JDWP(FragmentSocket([packet[:split], socket.timeout(), packet[split:]]))
        self.assertIsNone(client.next_event(0.01))
        actual = client.next_event(0.01)
        self.assertEqual(actual, payload)
        self.assertEqual(mod.parse_events(actual), (0, [{"kind": 99, "request_id": 0}]))

    def test_timeout_during_header_preserves_packet(self):
        self.check_timeout_fragment(5)

    def test_timeout_during_payload_preserves_packet(self):
        self.check_timeout_fragment(14)


class CaptureCheckpointTests(unittest.TestCase):
    def test_nonempty_output_is_rejected_without_writes_or_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source, jar, output = folder / "source.dim", folder / "operator.jar", folder / "output"
            source.write_bytes(b"source placeholder")
            jar.write_bytes(b"jar placeholder")
            output.mkdir()
            sentinel = output / "selected_method_checkpoint.json"
            sentinel.write_bytes(b'{"stage":"previous_run"}\n')
            before = {p.name: p.read_bytes() for p in output.iterdir()}
            args = SimpleNamespace(source_product=source, operator_jar=jar, output_dir=output)
            with patch.object(mod.subprocess, "Popen") as launch:
                with self.assertRaisesRegex(FileExistsError, "new or empty"):
                    mod.run_capture(args)
                launch.assert_not_called()
            self.assertEqual({p.name: p.read_bytes() for p in output.iterdir()}, before)

    def target(self):
        return {"overlap_index": 0, "block_index_zero_based": 4,
                "phase_array": np.array([0.4, -0.2]), "raw_weight_array": np.array([1.0, 0.0]),
                "spectral_separation_array_hz": np.array([4000., 4001.]), "coherence_array": np.array([1., 0.2])}

    def test_entry_arrays_survive_without_process_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            target = self.target()
            mod.save_selected_checkpoint(folder, target, [{"java_return_pixels": None}], "selected_arguments_captured")
            info = json.loads((folder / "selected_method_checkpoint.json").read_text())
            self.assertEqual(info["stage"], "selected_arguments_captured")
            self.assertIsNone(info["calls"][0]["java_return_pixels"])
            with np.load(folder / "selected_method_checkpoint.npz", allow_pickle=False) as z:
                np.testing.assert_array_equal(z["esd_phase"], target["phase_array"])
                np.testing.assert_array_equal(z["raw_weight"], target["raw_weight_array"])
            self.assertFalse(any(folder.glob("*.tmp")))

    def test_return_checkpoint_and_stage_event_are_durable(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            mod.append_capture_event(folder, "average_method_entry", overlap_index=0, block_index=4)
            mod.save_selected_checkpoint(folder, self.target(), [{"java_return_pixels": 0.007}], "selected_return_captured")
            info = json.loads((folder / "selected_method_checkpoint.json").read_text())
            self.assertEqual(info["calls"][0]["java_return_pixels"], 0.007)
            event = json.loads((folder / "capture_events.jsonl").read_text())
            self.assertEqual(event["event"], "average_method_entry")

    def test_optional_coherence_does_not_create_pickle_array(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            target = self.target()
            del target["coherence_array"]
            mod.save_selected_checkpoint(folder, target, [], "selected_arguments_captured")
            with np.load(folder / "selected_method_checkpoint.npz", allow_pickle=False) as z:
                self.assertEqual(set(z.files), {"esd_phase", "raw_weight", "spectral_separation_hz"})
                self.assertTrue(all(z[name].dtype.kind == "f" for name in z.files))

    def test_capture_stops_and_saves_after_selected_return(self):
        value = 0.4 / (2 * np.pi * 4000 * 0.002)

        def event(kind, body):
            return bytes([2]) + struct.pack(">I", 1) + bytes([kind]) + struct.pack(">I", 1) + body

        signature = mod.CLASS_SIGNATURE.encode()
        location = b"\x01" + mod.pack_id(13) + mod.pack_id(14) + struct.pack(">q", 0)
        events = [
            event(8, mod.pack_id(12) + b"\x01" + mod.pack_id(13) + struct.pack(">I", len(signature)) + signature + struct.pack(">I", 2)),
            event(2, mod.pack_id(12) + location),
            event(42, mod.pack_id(12) + location + b"D" + struct.pack(">d", value)),
        ]

        class FakeProcess:
            returncode = None
            def poll(self): return self.returncode
            def terminate(self): self.returncode = -15
            def wait(self, timeout=None): return self.returncode
            def kill(self): self.returncode = -9

        class FakeSocket:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def bind(self, address): pass
            def getsockname(self): return ("127.0.0.1", 12345)
            def settimeout(self, seconds): pass
            def sendall(self, value): pass
            def recv(self, count): return b"JDWP-Handshake"
            def close(self): pass

        class FakeClient:
            def __init__(self, sock):
                self.events = []; self.pending = events.copy(); self.exit_requests = []
                FakeClient.last = self
            def read_exact(self, count): return b"JDWP-Handshake"
            def command(self, *args): return struct.pack(">IIIII", 8, 8, 8, 8, 8)
            def set_class_prepare(self, name): return 100
            def resume(self): pass
            def next_event(self, timeout): return self.pending.pop(0) if self.pending else None
            def methods(self, class_id):
                return [{"id": 14, "name": mod.AVERAGE_METHOD, "signature": mod.AVERAGE_SIGNATURE, "modifiers": 0},
                        {"id": 15, "name": mod.APPLY_METHOD, "signature": "(Ljava/lang/String;Ljava/lang/String;IILjava/awt/Rectangle;Ljava/awt/Rectangle;[DDZ)[LShiftData;", "modifiers": 0}]
            def set_breakpoint(self, *args): return 101
            def set_method_exit(self, class_id, thread_id=None): self.exit_requests.append((class_id, thread_id)); return 102
            def clear_request(self, *args): pass
            def frames(self, *args): return [{"id": 77, "method_id": 14}, {"id": 88, "method_id": 15}]
            def frame_values(self, thread, frame, slots):
                values = ({0: 11, 1: 21, 2: 22, 3: 23} if frame == 77 else
                          {1: 31, 2: 32, 3: 0, 4: 4, 5: 41, 6: 42, 7: 51, 8: 0.02, 10: False})
                return {slot: (tag, values[slot]) for slot, tag in slots}
            def fields(self, type_id):
                if type_id == 13:
                    return [{"id": 1, "name": "azimuthTimeInterval", "signature": "D", "modifiers": 0}]
                return [{"id": i, "name": name, "signature": "I", "modifiers": 0} for i, name in enumerate(("x", "y", "width", "height"))]
            def object_values(self, object_id, fields):
                values = ({"azimuthTimeInterval": 0.002} if object_id == 11 else {"x": 0, "y": 0, "width": 2, "height": 1})
                return {field["name"]: values[field["name"]] for field in fields}
            def reference_type(self, object_id): return 99
            def string_value(self, object_id): return "IW2" if object_id == 31 else "VV"
            def double_array(self, object_id): return np.array({21: [0.4, 0.4], 22: [1., 1.], 23: [4000., 4000.]}[object_id])

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source, jar = folder / "source.dim", folder / "operator.jar"
            source.write_text('<root><MDATTR name="line_time_interval">0.002</MDATTR></root>')
            jar.write_bytes(b"offline fake; not a SNAP JAR")
            args = SimpleNamespace(source_product=source, operator_jar=jar, output_dir=folder / "output", gpt=Path("unused"),
                                   selected_overlap=0, selected_block=4, timeout_seconds=0.1, run_synthetic_controls=False)
            fake_process = FakeProcess()
            with patch.object(mod.subprocess, "Popen", return_value=fake_process), patch.object(mod.socket, "socket", return_value=FakeSocket()), patch.object(mod.socket, "create_connection", return_value=FakeSocket()), patch.object(mod, "JDWP", FakeClient):
                result = mod.run_capture(args)
            self.assertTrue(result["gpt_terminated_after_selected_capture"])
            self.assertEqual(result["java_return_pixels"], value)
            self.assertFalse(result["synthetic_controls_requested"])
            self.assertIsNone(result["synthetic_controls_same_installed_method"])
            self.assertEqual(FakeClient.last.exit_requests, [(13, 12)])
            self.assertTrue((args.output_dir / "snap_java_capture_results.json").is_file())
            checkpoint = json.loads((args.output_dir / "selected_method_checkpoint.json").read_text())
            self.assertEqual(checkpoint["stage"], "selected_return_captured")


if __name__ == "__main__":
    unittest.main()
