"""Capture the installed SNAP Average method through its live JDWP call site.

This launches only Enhanced-Spectral-Diversity on an existing pre-ESD DIMAP
product.  It does not repeat SAFE/orbit/DEM geometry processing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pathlib
import socket
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import numpy as np


CLASS_NAME = "eu.esa.sar.sentinel1.gpf.SpectralDiversityOp"
CLASS_SIGNATURE = "L" + CLASS_NAME.replace(".", "/") + ";"
AVERAGE_METHOD = "estimateAzimuthShiftWithAverage"
AVERAGE_SIGNATURE = "([D[D[D)D"
APPLY_METHOD = "applyESDToBlockStack"
ID_SIZE = 8


class Cursor:
    def __init__(self, data: bytes):
        self.data = memoryview(data)
        self.pos = 0

    def take(self, n: int) -> bytes:
        out = bytes(self.data[self.pos : self.pos + n])
        if len(out) != n:
            raise EOFError("short JDWP payload")
        self.pos += n
        return out

    def u1(self) -> int:
        return self.take(1)[0]

    def u2(self) -> int:
        return struct.unpack(">H", self.take(2))[0]

    def u4(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def i4(self) -> int:
        return struct.unpack(">i", self.take(4))[0]

    def i8(self) -> int:
        return struct.unpack(">q", self.take(8))[0]

    def f4(self) -> float:
        return struct.unpack(">f", self.take(4))[0]

    def f8(self) -> float:
        return struct.unpack(">d", self.take(8))[0]

    def string(self) -> str:
        return self.take(self.u4()).decode("utf-8", "replace")


def pack_id(value: int) -> bytes:
    return int(value).to_bytes(ID_SIZE, "big", signed=False)


def read_tagged(cursor: Cursor):
    tag = chr(cursor.u1())
    if tag in "[Lsgltc":
        return tag, int.from_bytes(cursor.take(ID_SIZE), "big")
    if tag == "D":
        return tag, cursor.f8()
    if tag == "F":
        return tag, cursor.f4()
    if tag == "J":
        return tag, cursor.i8()
    if tag == "I":
        return tag, cursor.i4()
    if tag == "C":
        return tag, cursor.u2()
    if tag == "S":
        return tag, struct.unpack(">h", cursor.take(2))[0]
    if tag == "B":
        return tag, struct.unpack(">b", cursor.take(1))[0]
    if tag == "Z":
        return tag, cursor.u1() != 0
    if tag == "V":
        return tag, None
    raise ValueError(f"Unsupported JDWP value tag {tag!r}")


class JDWP:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.next_id = 1
        self.events: list[bytes] = []
        self.incoming = bytearray()
        self.id_sizes = {"object": 8, "reference_type": 8, "method": 8, "field": 8, "frame": 8}

    def read_exact(self, n: int) -> bytes:
        parts = bytearray()
        while len(parts) < n:
            chunk = self.sock.recv(n - len(parts))
            if not chunk:
                raise EOFError("JDWP socket closed")
            parts.extend(chunk)
        return bytes(parts)

    def packet(self):
        # Timeouts may occur after a partial header or payload. Retain every
        # byte until the whole packet is available; TCP is a byte stream.
        while len(self.incoming) < 11:
            chunk = self.sock.recv(11 - len(self.incoming))
            if not chunk:
                raise EOFError("JDWP socket closed")
            self.incoming.extend(chunk)
        header = bytes(self.incoming[:11])
        length, packet_id, flags = struct.unpack(">IIB", header[:9])
        if length < 11:
            raise ValueError(f"Invalid JDWP packet length {length}")
        while len(self.incoming) < length:
            chunk = self.sock.recv(length - len(self.incoming))
            if not chunk:
                raise EOFError("JDWP socket closed")
            self.incoming.extend(chunk)
        payload = bytes(self.incoming[11:length])
        del self.incoming[:length]
        if flags == 0x80:
            return {"reply": True, "id": packet_id, "error": struct.unpack(">H", header[9:11])[0], "payload": payload}
        return {"reply": False, "id": packet_id, "command_set": header[9], "command": header[10], "payload": payload}

    def command(self, command_set: int, command: int, payload: bytes = b"") -> bytes:
        packet_id = self.next_id
        self.next_id += 1
        self.sock.sendall(struct.pack(">IIBBB", 11 + len(payload), packet_id, 0, command_set, command) + payload)
        while True:
            packet = self.packet()
            if packet["reply"] and packet["id"] == packet_id:
                if packet["error"]:
                    raise RuntimeError(f"JDWP {command_set}/{command} error {packet['error']}")
                return packet["payload"]
            if not packet["reply"] and packet["command_set"] == 64 and packet["command"] == 100:
                self.events.append(packet["payload"])

    def next_event(self, timeout: float = 5.0) -> bytes | None:
        if self.events:
            return self.events.pop(0)
        self.sock.settimeout(timeout)
        try:
            packet = self.packet()
        except socket.timeout:
            return None
        if packet["reply"]:
            return None
        if packet["command_set"] == 64 and packet["command"] == 100:
            return packet["payload"]
        return None

    def resume(self):
        self.command(1, 9)

    def set_class_prepare(self, class_name: str) -> int:
        modifier = b"\x05" + struct.pack(">I", len(class_name.encode())) + class_name.encode()
        payload = bytes([8, 2]) + struct.pack(">I", 1) + modifier
        return struct.unpack(">I", self.command(15, 1, payload))[0]

    def set_breakpoint(self, class_id: int, method_id: int) -> int:
        location = b"\x01" + pack_id(class_id) + pack_id(method_id) + struct.pack(">q", 0)
        payload = bytes([2, 2]) + struct.pack(">I", 1) + b"\x07" + location
        return struct.unpack(">I", self.command(15, 1, payload))[0]

    def set_method_exit(self, class_id: int, thread_id: int) -> int:
        # Arm this only while the selected Average frame is active. A
        # class-wide MethodExit request from startup pauses unrelated helpers.
        payload = bytes([42, 2]) + struct.pack(">I", 2)
        payload += b"\x04" + pack_id(class_id) + b"\x03" + pack_id(thread_id)
        return struct.unpack(">I", self.command(15, 1, payload))[0]

    def clear_request(self, kind: int, request_id: int):
        self.command(15, 2, bytes([kind]) + struct.pack(">I", request_id))

    def methods(self, class_id: int) -> list[dict]:
        c = Cursor(self.command(2, 5, pack_id(class_id)))
        result = []
        for _ in range(c.u4()):
            mid = int.from_bytes(c.take(ID_SIZE), "big")
            name, signature = c.string(), c.string()
            result.append({"id": mid, "name": name, "signature": signature, "modifiers": c.u4()})
        return result

    def fields(self, type_id: int) -> list[dict]:
        c = Cursor(self.command(2, 4, pack_id(type_id)))
        result = []
        for _ in range(c.u4()):
            fid = int.from_bytes(c.take(ID_SIZE), "big")
            name, signature = c.string(), c.string()
            result.append({"id": fid, "name": name, "signature": signature, "modifiers": c.u4()})
        return result

    def frames(self, thread_id: int, count: int = 5) -> list[dict]:
        payload = pack_id(thread_id) + struct.pack(">ii", 0, count)
        c = Cursor(self.command(11, 6, payload))
        result = []
        for _ in range(c.u4()):
            frame_id = int.from_bytes(c.take(ID_SIZE), "big")
            type_tag = c.u1()
            class_id = int.from_bytes(c.take(ID_SIZE), "big")
            method_id = int.from_bytes(c.take(ID_SIZE), "big")
            index = c.i8()
            result.append({"id": frame_id, "type_tag": type_tag, "class_id": class_id, "method_id": method_id, "index": index})
        return result

    def frame_values(self, thread_id: int, frame_id: int, slots: list[tuple[int, str]]) -> dict[int, tuple[str, object]]:
        payload = pack_id(thread_id) + pack_id(frame_id) + struct.pack(">I", len(slots))
        for slot, tag in slots:
            payload += struct.pack(">iB", slot, ord(tag))
        c = Cursor(self.command(16, 1, payload))
        count = c.u4()
        return {slots[i][0]: read_tagged(c) for i in range(count)}

    def array_length(self, array_id: int) -> int:
        return struct.unpack(">i", self.command(13, 1, pack_id(array_id)))[0]

    def double_array(self, array_id: int) -> np.ndarray:
        length = self.array_length(array_id)
        c = Cursor(self.command(13, 2, pack_id(array_id) + struct.pack(">ii", 0, length)))
        component_tag = chr(c.u1())
        if component_tag != "D":
            raise TypeError(f"Expected double[]; component tag was {component_tag!r}")
        returned_length = c.i4()
        if returned_length != length:
            raise RuntimeError(f"JDWP array length mismatch: requested {length}, returned {returned_length}")
        raw = c.take(8 * returned_length)
        if c.pos != len(c.data):
            raise RuntimeError("Unexpected trailing JDWP arrayregion bytes")
        return np.frombuffer(raw, dtype=">f8").astype(np.float64)

    def reference_type(self, object_id: int) -> int:
        c = Cursor(self.command(9, 1, pack_id(object_id)))
        c.u1()
        return int.from_bytes(c.take(ID_SIZE), "big")

    def object_values(self, object_id: int, fields: list[dict]) -> dict[str, object]:
        payload = pack_id(object_id) + struct.pack(">I", len(fields))
        for field in fields:
            payload += pack_id(field["id"])
        c = Cursor(self.command(9, 2, payload))
        count = c.i4()
        if count != len(fields):
            raise RuntimeError(f"JDWP field count mismatch: requested {len(fields)}, returned {count}")
        values = {}
        for field in fields:
            tag, value = read_tagged(c)
            values[field["name"]] = value
        if c.pos != len(c.data):
            raise RuntimeError("Unexpected trailing JDWP field-value bytes")
        return values

    def string_value(self, object_id: int) -> str:
        return Cursor(self.command(10, 1, pack_id(object_id))).string()

    def array_type(self) -> int:
        c = Cursor(self.command(1, 2, struct.pack(">I", 2) + b"[D"))
        if c.u4() != 1:
            raise RuntimeError("SNAP JVM did not report the double[] reference type")
        c.u1()
        type_id = int.from_bytes(c.take(ID_SIZE), "big")
        c.u4()
        return type_id

    def new_double_array(self, array_type_id: int, values: list[float]) -> int:
        c = Cursor(self.command(4, 1, pack_id(array_type_id) + struct.pack(">i", len(values))))
        tag, array_id = read_tagged(c)
        if tag != "[" or not array_id or c.pos != len(c.data):
            raise RuntimeError("Invalid tagged double[] allocation result")
        payload = pack_id(array_id) + struct.pack(">ii", 0, len(values))
        payload += b"".join(struct.pack(">d", float(v)) for v in values)
        self.command(13, 3, payload)
        return array_id

    def invoke_average(self, object_id: int, thread_id: int, method_id: int, arrays: tuple[list[float], list[float], list[float]]) -> float:
        array_type_id = self.array_type()
        array_ids = [self.new_double_array(array_type_id, values) for values in arrays]
        class_id = self.reference_type(object_id)
        payload = pack_id(object_id) + pack_id(thread_id) + pack_id(class_id) + pack_id(method_id) + struct.pack(">I", 3)
        payload += b"".join(b"[" + pack_id(array_id) for array_id in array_ids)
        payload += struct.pack(">I", 1)  # INVOKE_SINGLE_THREADED
        c = Cursor(self.command(9, 6, payload))
        tag, value = read_tagged(c)
        exception_tag, exception_id = read_tagged(c)
        if exception_tag not in "[Lsgltc" or c.pos != len(c.data):
            raise RuntimeError("Invalid tagged exception in JDWP invocation reply")
        if exception_id:
            raise RuntimeError("SNAP Average synthetic call threw a Java exception")
        if tag != "D":
            raise TypeError(f"SNAP Average returned {tag!r}, expected double")
        return float(value)


def parse_location(c: Cursor) -> dict:
    return {
        "type_tag": c.u1(),
        "class_id": int.from_bytes(c.take(ID_SIZE), "big"),
        "method_id": int.from_bytes(c.take(ID_SIZE), "big"),
        "index": c.i8(),
    }


def parse_events(payload: bytes) -> tuple[int, list[dict]]:
    c = Cursor(payload)
    policy, count = c.u1(), c.u4()
    result = []
    for _ in range(count):
        kind, request_id = c.u1(), c.u4()
        event = {"kind": kind, "request_id": request_id}
        if kind == 90:  # VMStart
            event["thread_id"] = int.from_bytes(c.take(ID_SIZE), "big")
        elif kind == 8:  # ClassPrepare
            event["thread_id"] = int.from_bytes(c.take(ID_SIZE), "big")
            event["type_tag"] = c.u1()
            event["class_id"] = int.from_bytes(c.take(ID_SIZE), "big")
            event["signature"] = c.string()
            event["status"] = c.u4()
        elif kind == 2:  # Breakpoint
            event["thread_id"] = int.from_bytes(c.take(ID_SIZE), "big")
            event["location"] = parse_location(c)
        elif kind == 42:  # MethodExitWithReturnValue
            event["thread_id"] = int.from_bytes(c.take(ID_SIZE), "big")
            event["location"] = parse_location(c)
            event["return_value"] = read_tagged(c)
        elif kind in (99, 100):
            pass
        else:
            raise ValueError(f"Unexpected JDWP event kind {kind}")
        result.append(event)
    return policy, result


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def product_line_interval(product: pathlib.Path) -> float | None:
    root = ET.parse(product).getroot()
    for item in root.iter("MDATTR"):
        if item.attrib.get("name") == "line_time_interval" and item.text:
            return float(item.text)
    return None


def scalar_replay(phases: np.ndarray, weights: np.ndarray, spectral: np.ndarray, dt: float) -> dict:
    n = len(phases)
    sum_df = 0.0
    sum_real = 0.0
    sum_imag = 0.0
    for phase, weight, df in zip(phases, weights, spectral, strict=True):
        sum_df += float(weight) * float(df)
        sum_real += float(weight) * math.cos(float(phase))
        sum_imag += float(weight) * math.sin(float(phase))
    avg_df = sum_df / n
    avg_real = sum_real / n
    avg_imag = sum_imag / n
    phase_angle = math.atan2(avg_imag, avg_real)
    return {
        "sample_count_N": n,
        "sum_weight_spectral_separation": sum_df,
        "sum_real": sum_real,
        "sum_imaginary": sum_imag,
        "average_spectral_separation": avg_df,
        "phase_angle_rad": phase_angle,
        "azimuth_time_interval_s": dt,
        "shift_pixels": phase_angle / (2.0 * math.pi * avg_df * dt),
    }


def parse_rectangle(client: JDWP, object_id: int, field_cache: dict[int, list[dict]]) -> dict:
    type_id = client.reference_type(object_id)
    fields = field_cache.setdefault(type_id, client.fields(type_id))
    wanted = [field for field in fields if field["name"] in {"x", "y", "width", "height"}]
    values = client.object_values(object_id, wanted)
    return {key: int(values[key]) for key in ("x", "y", "width", "height")}


def read_average_call_parameters(client: JDWP, thread_id: int, average_method_id: int, apply_method_id: int):
    """Read only signature-defined parameters, not compiler-dependent locals."""
    frames = client.frames(thread_id, 5)
    if (len(frames) < 2 or frames[0]["method_id"] != average_method_id
            or frames[1]["method_id"] != apply_method_id):
        raise RuntimeError("Expected Average frame and applyESDToBlockStack caller")
    average = client.frame_values(thread_id, frames[0]["id"], [(0, "L"), (1, "["), (2, "["), (3, "[")])
    caller = client.frame_values(thread_id, frames[1]["id"], [
        (1, "L"), (2, "L"), (3, "I"), (4, "I"), (5, "L"), (6, "L"),
        (7, "["), (8, "D"), (10, "Z"),
    ])
    return average, caller


def read_operator_dt(client: JDWP, object_id: int, class_id: int) -> float:
    """Read dt from the actual instance independently of synthetic controls."""
    fields = [field for field in client.fields(class_id)
              if field["name"] == "azimuthTimeInterval" and field["signature"] == "D"
              and not (field["modifiers"] & 0x0008)]
    if len(fields) != 1:
        raise RuntimeError("Could not locate instance azimuthTimeInterval double field")
    dt = float(client.object_values(object_id, fields)["azimuthTimeInterval"])
    if not (math.isfinite(dt) and dt > 0):
        raise RuntimeError("SNAP operator azimuthTimeInterval is not finite and positive")
    return dt


def append_capture_event(output: pathlib.Path, event: str, **fields) -> None:
    """Persist observed stages before later work can time out."""
    record = {"event": event, "unix_time_seconds": time.time(), **fields}
    with (output / "capture_events.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        stream.flush()


def save_selected_checkpoint(output: pathlib.Path, target: dict, calls: list[dict], stage: str) -> None:
    """Atomically retain complete selected inputs and current return status."""
    fields = {
        "phase_array": "esd_phase", "raw_weight_array": "raw_weight",
        "spectral_separation_array_hz": "spectral_separation_hz", "coherence_array": "coherence",
    }
    npz_path = output / "selected_method_checkpoint.npz"
    temporary_npz = output / "selected_method_checkpoint.npz.tmp"
    with temporary_npz.open("wb") as stream:
        np.savez_compressed(stream, **{saved: target[source] for source, saved in fields.items()
                                      if source in target and target[source] is not None})
    os.replace(temporary_npz, npz_path)
    record = {
        "stage": stage, "scientific_acceptance": False,
        "target": {key: value for key, value in target.items() if key not in fields},
        "calls": calls,
        "input_npz": {"name": npz_path.name, "sha256": sha256(npz_path)},
    }
    json_path = output / "selected_method_checkpoint.json"
    temporary_json = output / "selected_method_checkpoint.json.tmp"
    temporary_json.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary_json, json_path)


def run_capture(args) -> dict:
    source = args.source_product.resolve()
    output = args.output_dir.resolve()
    if not source.is_file() or not args.operator_jar.is_file():
        raise FileNotFoundError("Source DIMAP product and installed operator JAR must exist")
    if output.exists():
        if not output.is_dir() or next(output.iterdir(), None) is not None:
            raise FileExistsError(f"Output directory must be new or empty; refusing to mix capture runs: {output}")
    else:
        output.mkdir(parents=True, exist_ok=False)
    output_product = output / "p0820_esd_isolated_output.dim"
    log_path = output / "snap_gpt.log"
    userdir = output / "snap_userdir"
    userdir.mkdir(parents=True, exist_ok=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    command = [
        str(args.gpt),
        f"-J-Dsnap.userdir={userdir}",
        f"-J-agentlib:jdwp=transport=dt_socket,server=y,suspend=y,address=127.0.0.1:{port}",
        "Enhanced-Spectral-Diversity",
        f"-Ssource={source}",
        "-PesdEstimator=Average",
        "-PcohThreshold=0.3",
        "-PnumBlocksPerOverlap=10",
        "-PweightFunc=Linear",
        "-PdoNotWriteTargetBands=true",
        "-t",
        str(output_product),
        "-f",
        "BEAM-DIMAP",
    ]
    with log_path.open("wb") as log_stream:
        process = subprocess.Popen(command, cwd=output, stdout=log_stream, stderr=subprocess.STDOUT)
        sock = None
        target_return_captured = False
        terminated_after_capture = False
        try:
            for _ in range(300):
                if process.poll() is not None:
                    raise RuntimeError(f"SNAP exited before JDWP connected; exit={process.returncode}")
                try:
                    sock = socket.create_connection(("127.0.0.1", port), timeout=1)
                    break
                except OSError:
                    time.sleep(0.2)
            if sock is None:
                raise TimeoutError("Timed out waiting for SNAP JDWP listener")
            sock.settimeout(15)
            sock.sendall(b"JDWP-Handshake")
            client = JDWP(sock)
            if client.read_exact(14) != b"JDWP-Handshake":
                raise RuntimeError("SNAP JDWP handshake failed")
            append_capture_event(output, "jdwp_connected")
            sizes = Cursor(client.command(1, 7))
            values = [sizes.u4() for _ in range(5)]
            if values != [ID_SIZE] * 5:
                raise RuntimeError(f"Unexpected JDWP id sizes {values}")
            prepare_request = client.set_class_prepare(CLASS_NAME)
            client.resume()

            class_id = None
            method_table = {}
            average_method_id = None
            apply_method_id = None
            breakpoint_id = None
            exit_request_id = None
            calls: list[dict] = []
            active_by_thread: dict[int, list[int]] = {}
            exact_target = None
            synthetic = None
            numpy_capture: dict[str, np.ndarray] = {}
            field_cache: dict[int, list[dict]] = {}
            class_fields = None
            synthetic_error = None
            deadline = time.monotonic() + args.timeout_seconds

            while time.monotonic() < deadline:
                if process.poll() is not None and not client.events:
                    break
                try:
                    event_payload = client.next_event(timeout=2.0)
                except EOFError:
                    if process.poll() is not None:
                        break
                    raise
                if event_payload is None:
                    continue
                policy, events = parse_events(event_payload)
                for event in events:
                    if event["kind"] == 8 and event.get("signature") == CLASS_SIGNATURE:
                        class_id = event["class_id"]
                        methods = client.methods(class_id)
                        method_table = {m["id"]: m["name"] for m in methods}
                        avg = [m for m in methods if m["name"] == AVERAGE_METHOD and m["signature"] == AVERAGE_SIGNATURE]
                        caller_signature = "(Ljava/lang/String;Ljava/lang/String;IILjava/awt/Rectangle;Ljava/awt/Rectangle;[DDZ)"
                        apply = [m for m in methods if m["name"] == APPLY_METHOD and m["signature"].startswith(caller_signature)]
                        if len(avg) != 1 or len(apply) != 1:
                            raise RuntimeError("Expected installed SNAP Average/apply method signatures were not found")
                        average_method_id, apply_method_id = avg[0]["id"], apply[0]["id"]
                        if avg[0]["modifiers"] & 0x0008:
                            raise RuntimeError("Installed SNAP Average method was unexpectedly static")
                        breakpoint_id = client.set_breakpoint(class_id, average_method_id)
                        append_capture_event(output, "target_breakpoint_armed", class_id=class_id, method_id=average_method_id)
                        client.resume()
                        continue

                    if class_id is None:
                        continue
                    if event["kind"] == 2 and event.get("location", {}).get("method_id") == average_method_id:
                        thread_id = event["thread_id"]
                        average_values, apply_values = read_average_call_parameters(
                            client, thread_id, average_method_id, apply_method_id)
                        object_id = int(average_values[0][1])
                        overlap_index, block_index = int(apply_values[3][1]), int(apply_values[4][1])
                        call = {
                            "call_index_in_live_run": len(calls),
                            "thread_id": thread_id,
                            "overlap_index": overlap_index,
                            "block_index_zero_based": block_index,
                            "java_method_id": average_method_id,
                            "java_method_signature": AVERAGE_SIGNATURE,
                            "java_return_pixels": None,
                        }
                        calls.append(call)
                        active_by_thread.setdefault(thread_id, []).append(len(calls) - 1)
                        append_capture_event(output, "average_method_entry", **call)

                        if overlap_index == args.selected_overlap and block_index == args.selected_block:
                            if exact_target is not None:
                                raise RuntimeError("Selected overlap/block was called more than once")
                            dt_value = read_operator_dt(client, object_id, class_id)
                            rect1 = parse_rectangle(client, int(apply_values[5][1]), field_cache)
                            rect2 = parse_rectangle(client, int(apply_values[6][1]), field_cache)
                            phase = client.double_array(int(average_values[1][1]))
                            weight = client.double_array(int(average_values[2][1]))
                            spectral = client.double_array(int(average_values[3][1]))
                            if not (len(phase) == len(weight) == len(spectral)):
                                raise RuntimeError("Installed Average input arrays have different lengths")
                            exact_target = {
                                "overlap_index": overlap_index,
                                "block_index_zero_based": block_index,
                                "polarization": client.string_value(int(apply_values[2][1])),
                                "swath": client.string_value(int(apply_values[1][1])),
                                "block_rectangle_1_local_pixel_coordinates": rect1,
                                "block_rectangle_2_local_pixel_coordinates": rect2,
                                "search_boundary_pixels": float(apply_values[8][1]),
                                "use_periodogram": bool(apply_values[10][1]),
                                "azimuth_time_interval_from_operator_s": dt_value,
                                "array_length_N_including_zero_weights": int(len(phase)),
                                "rectangle_sample_count_product": int(rect1["width"] * rect1["height"]),
                                "array_order": "exact Java double[] argument order at method entry; full N retained",
                                "optional_coherence_capture": "not captured; no compiler-local slots are assumed",
                                "phase_array": phase,
                                "raw_weight_array": weight,
                                "spectral_separation_array_hz": spectral,
                            }
                            save_selected_checkpoint(output, exact_target, calls, "selected_arguments_captured")

                            # Method-only controls can run separately without depending
                            # on this raster path. Opt-in injection retains inputs first.
                            if getattr(args, "run_synthetic_controls", False):
                                try:
                                    client.clear_request(2, breakpoint_id)
                                    breakpoint_id = None
                                    base = ([0.4] * 3, [1.0] * 3, [4000.0] * 3)
                                    half_weight = ([0.4] * 3, [0.5] * 3, [4000.0] * 3)
                                    appended_zero = ([0.4] * 3 + [1.2], [1.0, 1.0, 1.0, 0.0], [4000.0] * 4)
                                    synthetic = {
                                        "base_equal_phase_unit_weights_constant_separation": client.invoke_average(object_id, thread_id, average_method_id, base),
                                        "weights_scaled_by_0_5": client.invoke_average(object_id, thread_id, average_method_id, half_weight),
                                        "zero_weight_appended_N_plus_1": client.invoke_average(object_id, thread_id, average_method_id, appended_zero),
                                        "dt_from_snap_operator_instance_s": dt_value,
                                        "test_vectors": {
                                            "phase_rad": base[0], "weight": base[1], "spectral_separation_hz": base[2],
                                            "scaled_weight": half_weight[1], "zero_appended_phase_rad": appended_zero[0],
                                            "zero_appended_weight": appended_zero[1], "zero_appended_spectral_separation_hz": appended_zero[2],
                                        },
                                    }
                                except Exception as exc:
                                    synthetic_error = f"{type(exc).__name__}: {exc}"
                                finally:
                                    if breakpoint_id is None:
                                        breakpoint_id = client.set_breakpoint(class_id, average_method_id)
                            exit_request_id = client.set_method_exit(class_id, thread_id)
                        client.resume()
                        continue

                    if event["kind"] == 42 and event.get("location", {}).get("method_id") == average_method_id:
                        thread_id = event["thread_id"]
                        pending = active_by_thread.get(thread_id, [])
                        if pending:
                            completed_call = calls[pending.pop()]
                            completed_call["java_return_pixels"] = event["return_value"][1]
                            append_capture_event(output, "average_method_return", **completed_call)
                            if (exact_target is not None and completed_call["overlap_index"] == args.selected_overlap
                                    and completed_call["block_index_zero_based"] == args.selected_block):
                                save_selected_checkpoint(output, exact_target, calls, "selected_return_captured")
                                target_return_captured = True
                                if exit_request_id is not None:
                                    client.clear_request(42, exit_request_id)
                                    exit_request_id = None
                        client.resume()
                        continue
                    if event["kind"] in (99, 100):
                        continue
                    client.resume()

                # ClassPrepare and all target events suspend the VM; unknown packets must not strand it.
                if policy == 2 and not events:
                    client.resume()
                if target_return_captured:
                    break

            if process.poll() is None and not target_return_captured:
                append_capture_event(output, "capture_timeout", target_return_captured=False,
                                     selected_arguments_captured=exact_target is not None, observed_calls=len(calls))
                raise TimeoutError(f"SNAP capture exceeded {args.timeout_seconds}s")
        finally:
            if sock is not None:
                sock.close()
            if process.poll() is None:
                terminated_after_capture = target_return_captured
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()

    if exact_target is None:
        raise RuntimeError(f"SNAP did not call selected overlap {args.selected_overlap}, block {args.selected_block}; inspect {log_path}")
    if exact_target["array_length_N_including_zero_weights"] != exact_target["rectangle_sample_count_product"]:
        raise RuntimeError("Captured N does not equal the selected block rectangle area")
    target_call = next((c for c in calls if c["overlap_index"] == args.selected_overlap and c["block_index_zero_based"] == args.selected_block), None)
    if target_call is None or target_call["java_return_pixels"] is None:
        raise RuntimeError("Could not capture the selected SNAP method's Java return value")

    phase = exact_target.pop("phase_array")
    weight = exact_target.pop("raw_weight_array")
    spectral = exact_target.pop("spectral_separation_array_hz")
    exact_target["sample_summaries"] = {
        "sum_raw_weight": float(np.sum(weight, dtype=np.float64)),
        "nonzero_weight_count": int(np.count_nonzero(weight)),
        "zero_weight_count": int(np.count_nonzero(weight == 0.0)),
        "complex_weighted_phase_sum": [float(np.sum(weight * np.cos(phase), dtype=np.float64)), float(np.sum(weight * np.sin(phase), dtype=np.float64))],
        "complex_weighted_phase_sum_numpy": [float(np.sum(weight * np.exp(1j * phase)).real), float(np.sum(weight * np.exp(1j * phase)).imag)],
        "normalized_resultant_by_sum_weights": float(abs(np.sum(weight * np.exp(1j * phase))) / np.sum(weight)) if np.sum(weight) > 0 else None,
        "min_max_raw_weight": [float(np.min(weight)), float(np.max(weight))],
        "finite_phase_weight_separation_counts": {
            "phase": int(np.isfinite(phase).sum()), "weight": int(np.isfinite(weight).sum()), "spectral_separation": int(np.isfinite(spectral).sum()),
        },
    }
    dt = exact_target["azimuth_time_interval_from_operator_s"]
    if dt is None or not (math.isfinite(dt) and dt > 0):
        raise RuntimeError("Could not establish a finite positive SNAP azimuthTimeInterval")
    python_result = scalar_replay(phase, weight, spectral, dt)
    npz_path = output / "p0820_snap_java_average_block4_inputs.npz"
    np.savez_compressed(npz_path, esd_phase=phase, raw_weight=weight, spectral_separation_hz=spectral)
    record = {
        "capture_mode": "live JDWP breakpoint and MethodExitWithReturnValue on installed SNAP process",
        "scientific_acceptance": False,
        "snap_operator_class": CLASS_NAME,
        "snap_method": AVERAGE_METHOD,
        "snap_method_signature": AVERAGE_SIGNATURE,
        "operator_jar": {
            "path_at_capture": str(args.operator_jar.resolve()), "sha256": sha256(args.operator_jar),
            "actual_loaded_class_source_verified": False,
            "provenance_limit": "Hash of the supplied path only; this JDWP capture does not verify the loaded class CodeSource.",
        },
        "source_product": {"path_at_capture": str(source), "sha256": sha256(source), "line_time_interval_metadata_s": product_line_interval(source)},
        "gpt_exit_code": process.returncode,
        "gpt_terminated_after_selected_capture": terminated_after_capture,
        "selected_block_preregistered_before_run": {"overlap_index": args.selected_overlap, "block_index_zero_based": args.selected_block},
        "all_method_calls": calls,
        "target_block": {
            key: value for key, value in exact_target.items() if key != "coherence_array"
        },
        "azimuth_time_interval_used_s": dt,
        "java_return_pixels": target_call["java_return_pixels"],
        "python_scalar_replay": python_result,
        "java_minus_python_pixels": target_call["java_return_pixels"] - python_result["shift_pixels"],
        "synthetic_controls_same_installed_method": synthetic,
        "synthetic_control_error": synthetic_error,
        "synthetic_controls_requested": bool(getattr(args, "run_synthetic_controls", False)),
        "input_arrays_npz": {"name": npz_path.name, "sha256": sha256(npz_path)},
        "snap_gpt_log": {"name": log_path.name, "sha256": sha256(log_path)},
        "gpt_command": command,
    }
    (output / "snap_java_capture_results.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpt", type=pathlib.Path, required=True)
    parser.add_argument("--operator-jar", type=pathlib.Path, required=True)
    parser.add_argument("--source-product", type=pathlib.Path, required=True)
    parser.add_argument("--output-dir", type=pathlib.Path, required=True)
    parser.add_argument("--selected-overlap", type=int, default=0)
    parser.add_argument("--selected-block", type=int, default=4)
    parser.add_argument("--timeout-seconds", type=int, default=1200)
    parser.add_argument("--run-synthetic-controls", action="store_true", help="Opt-in calls after selected inputs are checkpointed; method-only probe is independent")
    args = parser.parse_args()
    result = run_capture(args)
    print(json.dumps({k: result[k] for k in ("capture_mode", "gpt_exit_code", "selected_block_preregistered_before_run", "java_return_pixels", "python_scalar_replay", "java_minus_python_pixels", "synthetic_controls_same_installed_method", "synthetic_control_error", "input_arrays_npz", "snap_gpt_log")}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
