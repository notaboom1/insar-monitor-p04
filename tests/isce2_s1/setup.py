"""Wheel policy for the package's private ctypes library.

The native code has a C ABI and does not depend on the Python extension ABI.
Release wheels must therefore be platform-specific ``py3-none-<platform>``,
with Root-Is-Purelib false. This file never builds or downloads native code.
Source-only PEP 660 editable installs remain usable with the Python backend.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
import struct
import sysconfig

from setuptools import Distribution, setup
from setuptools.command.bdist_wheel import bdist_wheel
from setuptools.errors import SetupError

PROJECT_ROOT = Path(__file__).resolve().parent
_EXPECTED = {"dll": "isce2_s1_native.dll", "so": "libisce2_s1_native.so",
             "dylib": "libisce2_s1_native.dylib"}


def _normalize_platform(value):
    return value.lower().replace("-", "_").replace(".", "_").replace(" ", "_")


def native_files(directory):
    """Only inspect binaries in this package's private lib directory."""
    directory = Path(directory)
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.iterdir()
                  if path.is_file() and path.suffix.lower() in {".dll", ".so", ".dylib", ".pyd"})


def _pe_header(path):
    raw = Path(path).read_bytes()
    if len(raw) < 64 or raw[:2] != b"MZ":
        raise SetupError(f"Native DLL is not a PE image: {path.name}")
    offset = struct.unpack_from("<I", raw, 0x3C)[0]
    if offset < 64 or offset + 26 > len(raw) or raw[offset:offset + 4] != b"PE\0\0":
        raise SetupError(f"Invalid PE header: {path.name}")
    machine = struct.unpack_from("<H", raw, offset + 4)[0]
    flags = struct.unpack_from("<H", raw, offset + 22)[0]
    magic = struct.unpack_from("<H", raw, offset + 24)[0]
    if machine != 0x8664 or magic != 0x20B or not flags & 0x2000:
        raise SetupError("Windows payload must contain AMD64 PE32+ DLLs")


def _inspect_native_pe(path):
    helper = PROJECT_ROOT / "tools" / "build_windows_cross.py"
    if not helper.is_file():
        raise SetupError("Missing tools/build_windows_cross.py required for native DLL inspection")
    spec = importlib.util.spec_from_file_location("isce2_s1_build_pe_policy", helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        report = module.inspect_pe(path)
    except (ValueError, IndexError, struct.error, UnicodeError) as exc:
        raise SetupError(f"Native AMD64 DLL failed PE/ABI inspection: {exc}") from exc
    if report.get("machine") != "AMD64" or not report.get("is_dll"):
        raise SetupError("Native library must be an inspected AMD64 PE DLL")


def _check_elf(path, platform_tag):
    with Path(path).open("rb") as source:
        header = source.read(64)
    if len(header) < 20 or header[:4] != b"\x7fELF" or header[4] not in (1, 2) or header[5] not in (1, 2):
        raise SetupError(f"Native .so is not a valid ELF library: {path.name}")
    byte_order = "<" if header[5] == 1 else ">"
    kind, machine = struct.unpack_from(byte_order + "HH", header, 16)
    architectures = {62: (2, "x86_64"), 183: (2, "aarch64"), 3: (1, "i686"),
                     40: (1, "armv7l"), 21: (2, "ppc64le" if header[5] == 1 else "ppc64"),
                     22: (2, "s390x")}
    expected = architectures.get(machine)
    if kind != 3 or expected is None or header[4] != expected[0] or not platform_tag.endswith("_" + expected[1]):
        raise SetupError(f"ELF library architecture does not match host platform {platform_tag}")


def _check_macho(path, platform_tag):
    with Path(path).open("rb") as source:
        header = source.read(8192)
    if len(header) < 12:
        raise SetupError("Native dylib has a truncated Mach-O header")
    magic = header[:4]
    if magic in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"):
        endian = "<" if magic == b"\xcf\xfa\xed\xfe" else ">"
        cpu, subtype, filetype = struct.unpack_from(endian + "III", header, 4)
        if filetype != 6:
            raise SetupError("Mach-O payload is not a dynamic library")
        cpus = {cpu}
    elif magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
        number = struct.unpack_from(">I", header, 4)[0]
        size = 20 if magic == b"\xca\xfe\xba\xbe" else 32
        if number < 1 or 8 + number * size > len(header):
            raise SetupError("Invalid universal Mach-O header")
        cpus = {struct.unpack_from(">I", header, 8 + i * size)[0] for i in range(number)}
    else:
        raise SetupError("Native .dylib is not a supported Mach-O dynamic library")
    expected = ({0x01000007, 0x0100000C} if platform_tag.endswith("_universal2") else
                {0x01000007} if platform_tag.endswith("_x86_64") else
                {0x0100000C} if platform_tag.endswith("_arm64") else set())
    if not expected or not expected.issubset(cpus):
        raise SetupError(f"Mach-O architectures do not match host platform {platform_tag}")


def native_platform(directory, requested=None, host_platform=None):
    """Return a verified wheel platform, or None for a source-only tree.

    PE AMD64 is cross-packagable. ELF and Mach-O use the current build host's
    platform and architecture; this policy never invents a manylinux claim.
    JSON build reports are provenance, not binary evidence, and are ignored.
    """
    directory = Path(directory)
    binaries = native_files(directory)
    if not binaries:
        return None
    families = {path.suffix.lower()[1:] for path in binaries}
    if "pyd" in families or any(".cpython-" in path.name or ".abi3." in path.name for path in binaries):
        raise SetupError("Python-ABI extensions are not supported by this ctypes-only wheel policy")
    if len(families) != 1:
        raise SetupError("Mixed-platform native binaries in package lib; remove stale build outputs")
    family = families.pop()
    expected = _EXPECTED[family]
    primary = next((path for path in binaries if path.name == expected), None)
    if primary is None:
        raise SetupError(f"Native payload is missing its required main library {expected}")
    host = _normalize_platform(host_platform or sysconfig.get_platform())
    if family == "dll":
        for path in binaries:
            _pe_header(path)
        _inspect_native_pe(primary)
        platform_tag = "win_amd64"
    elif family == "so":
        if not host.startswith("linux_"):
            raise SetupError("ELF .so release wheels must be built on a matching Linux host")
        for path in binaries:
            _check_elf(path, host)
        platform_tag = host
    else:
        if not host.startswith("macosx_"):
            raise SetupError("Mach-O .dylib release wheels must be built on a matching macOS host")
        for path in binaries:
            _check_macho(path, host)
        # Use wheel's Mach-O deployment-target inspection rather than claiming
        # the Python runtime's minimum macOS version for a newer native dylib.
        from wheel.macosx_libfile import calculate_macosx_platform_tag
        _, major, minor, architecture = host.split("_", 3)
        raw_tag = f"macosx-{major}.{minor}-{architecture}"
        platform_tag = _normalize_platform(calculate_macosx_platform_tag(str(directory), raw_tag))
    if requested and _normalize_platform(requested) != platform_tag:
        raise SetupError(f"Requested wheel platform {requested!r} contradicts native payload platform {platform_tag!r}")
    return platform_tag


class CtypesDistribution(Distribution):
    """Install the ctypes-bearing package in wheel platlib without compiling."""

    def has_ext_modules(self):
        return bool(native_files(PROJECT_ROOT / "src" / "isce2_s1" / "lib")) or super().has_ext_modules()


class NativeWheel(bdist_wheel):
    def initialize_options(self):
        super().initialize_options()
        self._requested_platform = None
        self._release_build = False

    def finalize_options(self):
        requested = self.plat_name
        super().finalize_options()
        self._requested_platform = requested
        self._apply_policy()

    def _apply_policy(self, require_native=False):
        platform_tag = native_platform(PROJECT_ROOT / "src" / "isce2_s1" / "lib",
                                       requested=self._requested_platform)
        if platform_tag is None:
            if require_native:
                raise SetupError("Release wheel requires a native library. Run python tools/build_native.py first; "
                                 "for Windows use tools/build_windows.ps1 or an inspected AMD64 DLL. "
                                 "Source-only editable installs may use the Python backend.")
            self.root_is_pure = True
            return None
        self.root_is_pure = False
        self.plat_name = platform_tag
        return platform_tag

    def get_tag(self):
        platform_tag = self._apply_policy(require_native=self._release_build)
        if platform_tag is None:
            # Used by metadata generation and source-only PEP 660 editable
            # installs. run() rejects a native-free distributable wheel.
            return "py3", "none", "any"
        if self._release_build:
            # build/lib can retain foreign binaries from a previous build even
            # when source lib is clean. Reject them before writing the archive.
            for directory in Path(self.bdist_dir).rglob("isce2_s1/lib"):
                if native_platform(directory, requested=platform_tag) != platform_tag:
                    raise SetupError("Staged wheel native payload disagrees with source; clean stale build outputs")
        return "py3", "none", platform_tag

    def run(self):
        self._apply_policy(require_native=True)
        self._release_build = True
        try:
            return super().run()
        finally:
            self._release_build = False


if __name__ == "__main__":
    setup(distclass=CtypesDistribution, cmdclass={"bdist_wheel": NativeWheel})
