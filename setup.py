"""Keep wheel platform tags aligned with the native libraries they carry."""
from __future__ import annotations

from pathlib import Path
import sys

from setuptools import Distribution, setup
from setuptools.command.build_py import build_py
from wheel.bdist_wheel import bdist_wheel


_SUFFIXES = {"win32": ".dll", "linux": ".so", "darwin": ".dylib"}
_TARGET_SUFFIX = _SUFFIXES.get(sys.platform)


def _native_directories(root: Path) -> tuple[Path, ...]:
    return (root / "src/psinsar/_native", root / "src/isce2_s1/lib")


def _target_native_assets(root: Path) -> list[Path]:
    if _TARGET_SUFFIX is None:
        return []
    return [path for directory in _native_directories(root)
            for path in directory.glob("*" + _TARGET_SUFFIX) if path.is_file()]


class NativeAwareDistribution(Distribution):
    def has_ext_modules(self):
        return bool(_target_native_assets(Path(__file__).resolve().parent))


class TargetNativeBuildPy(build_py):
    def run(self):
        super().run()
        if _TARGET_SUFFIX is None:
            return
        for package in (Path(self.build_lib) / "psinsar/_native",
                        Path(self.build_lib) / "isce2_s1/lib"):
            if not package.exists():
                continue
            for path in package.iterdir():
                if path.is_file() and path.suffix.lower() in {".dll", ".so", ".dylib"} and path.suffix.lower() != _TARGET_SUFFIX:
                    path.unlink()


class PlatformNativeWheel(bdist_wheel):
    def finalize_options(self):
        super().finalize_options()
        if _target_native_assets(Path(__file__).resolve().parent):
            self.root_is_pure = False

    def get_tag(self):
        python_tag, abi_tag, platform_tag = super().get_tag()
        if _target_native_assets(Path(__file__).resolve().parent):
            return "py3", "none", platform_tag
        return python_tag, abi_tag, platform_tag


setup(distclass=NativeAwareDistribution,
      cmdclass={"build_py": TargetNativeBuildPy, "bdist_wheel": PlatformNativeWheel})
