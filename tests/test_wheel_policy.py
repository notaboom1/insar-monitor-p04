"""Packaging metadata tests, without compiling or executing native libraries.

ELF/Mach-O header fixtures exercise tagging rules only. Windows policy tests
also use the delivered PE DLL when present and validate its actual exported C
ABI through the build helper. These tests do not claim Windows execution.
"""
from email.parser import Parser
import importlib.util
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch

from setuptools.errors import SetupError

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("isce2_s1_wheel_policy", ROOT / "tests/isce2_s1/setup.py")
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


def elf_header(machine=62, bits=2):
    result = bytearray(64)
    result[:7] = b"\x7fELF" + bytes([bits, 1, 1])
    struct.pack_into("<HH", result, 16, 3, machine)
    return bytes(result)


def macho_header(cpu=0x0100000C):
    return b"\xcf\xfa\xed\xfe" + struct.pack("<IIIIIII", cpu, 0, 6, 0, 0, 0, 0)


class WheelPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = self.root / "src" / "isce2_s1" / "lib"
        self.lib.mkdir(parents=True)
        (self.root / "tools").mkdir()
        shutil.copyfile(ROOT / "tools" / "build_windows_cross.py",
                        self.root / "tools" / "build_windows_cross.py")
        self.root_patch = patch.object(policy, "PROJECT_ROOT", self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)

    def linux_library(self):
        path = self.lib / "libisce2_s1_native.so"
        path.write_bytes(elf_header())
        return path

    def windows_library(self):
        source = ROOT / "prebuilt" / "windows-x86_64" / "isce2_s1_native.dll"
        if not source.is_file():
            source = ROOT / "src" / "isce2_s1" / "lib" / "isce2_s1_native.dll"
        if not source.is_file():
            self.skipTest("An actual AMD64 DLL is needed for PE export validation")
        target = self.lib / "isce2_s1_native.dll"
        shutil.copyfile(source, target)
        return target

    def command(self, requested=None, commands=None):
        distribution = policy.CtypesDistribution({"name": "isce2-s1", "version": "0.1.0"})
        distribution.commands = [] if commands is None else commands
        command = policy.NativeWheel(distribution)
        # Avoid an unrelated egg_info write in the real source tree.
        info = self.root / "isce2_s1-0.1.0.dist-info"
        info.mkdir(exist_ok=True)
        command.dist_info_dir = str(info)
        command.bdist_dir = str(self.root / "wheel-stage")
        command.plat_name = requested
        command.ensure_finalized()
        return command

    def metadata(self, command):
        info = self.root / "metadata.dist-info"
        info.mkdir(exist_ok=True)
        command.write_wheelfile(str(info))
        return Parser().parsestr((info / "WHEEL").read_text())

    def test_linux_wheel_is_platform_specific_without_python_abi_binding(self):
        self.linux_library()
        with patch.object(policy.sysconfig, "get_platform", return_value="linux-x86_64"):
            command = self.command()
            self.assertEqual(command.get_tag(), ("py3", "none", "linux_x86_64"))
            self.assertFalse(command.root_is_pure)
            metadata = self.metadata(command)
        self.assertEqual(metadata["Root-Is-Purelib"], "false")
        self.assertEqual(metadata["Tag"], "py3-none-linux_x86_64")
        self.assertTrue(command.distribution.has_ext_modules())

    def test_verified_windows_dll_cross_packages_as_amd64(self):
        self.windows_library()
        with patch.object(policy.sysconfig, "get_platform", return_value="linux-x86_64"):
            command = self.command()
            self.assertEqual(command.get_tag(), ("py3", "none", "win_amd64"))
            metadata = self.metadata(command)
        self.assertEqual(metadata["Root-Is-Purelib"], "false")
        self.assertEqual(metadata["Tag"], "py3-none-win_amd64")

    def test_build_windows_explicit_platform_option_is_accepted(self):
        self.windows_library()
        command = self.command(requested="win_amd64")
        self.assertEqual(command.get_tag(), ("py3", "none", "win_amd64"))

    def test_explicit_tag_cannot_mislabel_linux_as_windows(self):
        self.linux_library()
        with patch.object(policy.sysconfig, "get_platform", return_value="linux-x86_64"):
            with self.assertRaisesRegex(SetupError, "contradicts"):
                self.command(requested="win_amd64")

    def test_manylinux_claim_requires_external_repair_not_platform_override(self):
        self.linux_library()
        with self.assertRaisesRegex(SetupError, "contradicts"):
            policy.native_platform(self.lib, requested="manylinux_2_28_x86_64", host_platform="linux-x86_64")

    def test_mixed_platform_binaries_rejected_even_with_a_target_tag(self):
        self.linux_library()
        (self.lib / "isce2_s1_native.dll").write_bytes(b"not needed for mixed-family rejection")
        with self.assertRaisesRegex(SetupError, "Mixed-platform"):
            policy.native_platform(self.lib, requested="win_amd64")

    def test_json_reports_do_not_count_as_a_native_library(self):
        (self.lib / "build-report.json").write_text('{"machine":"AMD64"}')
        self.assertIsNone(policy.native_platform(self.lib))
        self.assertFalse(policy.CtypesDistribution().has_ext_modules())

    def test_source_only_editable_metadata_and_release_failure_are_distinct(self):
        command = self.command(commands=["editable_wheel"])
        self.assertEqual(command.get_tag(), ("py3", "none", "any"))
        self.assertEqual(self.metadata(command)["Root-Is-Purelib"], "true")
        with patch.object(policy.bdist_wheel, "run") as parent_run:
            with self.assertRaisesRegex(SetupError, "build_native.py"):
                command.run()
            parent_run.assert_not_called()

    def test_missing_main_library_is_not_replaced_by_runtime_dll(self):
        (self.lib / "runtime.dll").write_bytes(b"unrelated")
        with self.assertRaisesRegex(SetupError, "missing its required main library"):
            policy.native_platform(self.lib)

    def test_non_pe_dll_and_wrong_architecture_are_rejected(self):
        target = self.lib / "isce2_s1_native.dll"
        target.write_bytes(b"not a DLL")
        with self.assertRaisesRegex(SetupError, "PE image"):
            policy.native_platform(self.lib)
        target = self.windows_library()
        raw = bytearray(target.read_bytes())
        offset = struct.unpack_from("<I", raw, 0x3C)[0]
        struct.pack_into("<H", raw, offset + 4, 0xAA64)
        target.write_bytes(raw)
        with self.assertRaisesRegex(SetupError, "AMD64"):
            policy.native_platform(self.lib)

    def test_native_dll_must_export_the_real_c_abi(self):
        target = self.windows_library()
        raw = bytearray(target.read_bytes())
        offset = struct.unpack_from("<I", raw, 0x3C)[0]
        # Remove the export directory while retaining a valid AMD64 DLL header.
        struct.pack_into("<II", raw, offset + 24 + 112, 0, 0)
        target.write_bytes(raw)
        with self.assertRaisesRegex(SetupError, "PE/ABI inspection"):
            policy.native_platform(self.lib)

    def test_python_extension_cannot_claim_ctypes_abi_independence(self):
        (self.lib / "extension.pyd").write_bytes(b"python ABI bound")
        with self.assertRaisesRegex(SetupError, "Python-ABI"):
            policy.native_platform(self.lib)

    def test_elf_architecture_must_match_host(self):
        self.linux_library().write_bytes(elf_header(machine=183))
        with self.assertRaisesRegex(SetupError, "architecture"):
            policy.native_platform(self.lib, host_platform="linux-x86_64")
        self.assertEqual(policy.native_platform(self.lib, host_platform="linux-aarch64"), "linux_aarch64")

    def test_elf_is_not_tagged_for_a_windows_host(self):
        self.linux_library()
        with self.assertRaisesRegex(SetupError, "matching Linux host"):
            policy.native_platform(self.lib, host_platform="win-amd64")

    def test_macos_dylib_tag_uses_host_architecture(self):
        (self.lib / "libisce2_s1_native.dylib").write_bytes(macho_header())
        self.assertEqual(policy.native_platform(self.lib, host_platform="macosx-11.0-arm64"), "macosx_11_0_arm64")
        with self.assertRaisesRegex(SetupError, "architectures"):
            policy.native_platform(self.lib, host_platform="macosx-11.0-x86_64")

    def test_stale_mixed_binaries_in_wheel_stage_are_rejected(self):
        self.linux_library()
        with patch.object(policy.sysconfig, "get_platform", return_value="linux-x86_64"):
            command = self.command()
            staged = Path(command.bdist_dir) / "isce2_s1" / "lib"
            staged.mkdir(parents=True)
            (staged / "libisce2_s1_native.so").write_bytes(elf_header())
            (staged / "isce2_s1_native.dll").write_bytes(b"stale")
            command._release_build = True
            with self.assertRaisesRegex(SetupError, "Mixed-platform"):
                command.get_tag()


if __name__ == "__main__":
    unittest.main()
