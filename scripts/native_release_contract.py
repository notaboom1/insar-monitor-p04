"""Canonical source/test paths required by the Windows native release gates."""
from pathlib import Path

PS_ENGINE_ROOT = Path("third_party/psinsar-engine-0.2.0")
PS_NATIVE_ROOT = PS_ENGINE_ROOT / "native"
PS_KERNEL_SOURCE = PS_NATIVE_ROOT / "pskernels.cpp"
PS_LICENSE = PS_ENGINE_ROOT / "LICENSE"
PS_NOTICE = PS_ENGINE_ROOT / "NOTICE.md"
PS_NATIVE_TEST = PS_ENGINE_ROOT / "tests/test_native.py"

REQUIRED_NATIVE_RELEASE_INPUTS = (
    Path("pyproject.toml"),
    Path("scripts/build_native_desktop_windows.py"),
    Path("scripts/check_native_release_inputs.py"),
    Path("scripts/verify_installed_ps_wheel.py"),
    Path("scripts/accept_native_desktop_installer.ps1"),
    Path("setup.py"),
    Path(".github/workflows/native-desktop.yml"),
    Path(".github/workflows/native-sbas.yml"),
    Path("src/insar_monitor/resources.py"),
    Path("src/insar_monitor/bulk_observations.py"),
    Path("src/insar_monitor/local_imagery.py"),
    Path("src/insar_monitor/observation_bundle.py"),
    Path("tests/test_bulk_observations.py"),
    Path("src/insar_monitor/desktop_web/app.js"),
    *(Path("src/insar_monitor/desktop_web") / name for name in (
        "index.html", "workspace.css", "workspace.js", "workflow.css", "project-workflow.js",
        "geo-map.js", "result-map.js", "basemap.js", "local-imagery-ui.js", "mapbox-logo.svg", "style.css", "design-tokens.css", "theme.css", "theme-init.js",
        "sarvex.ico", "sarvex-icon-32.png", "sarvex-icon-96.png", "sarvex-logo-light.png",
        "sarvex-wordmark-dark.svg", "sarvex-wordmark-light.svg", "parameter-guide.html",
    )),
    *(Path("packaging/native_desktop") / name for name in (
        "launcher.c", "launcher.rc", "installer.nsi", "sarvex.ico",
        "sarvex-installer-header.bmp", "sarvex-installer-welcome.bmp",
    )),
    Path("scripts/browser_smoke.py"),
    Path("src/insar_monitor/desktop_examples/fernandina/manifest.json"),
    Path("src/insar_monitor/desktop_examples/fernandina/crop.h5"),
    Path("src/insar_monitor/desktop_examples/fernandina/expected.npz"),
    Path("tests/test_native_desktop.py"),
    Path("tests/test_native_geometry.py"),
    Path("tests/test_native_sbas_acceptance.py"),
    Path("tests/test_api_base_install.py"),
    Path("tests/test_native_pipeline.py"),
    Path("tests/test_native_desktop.py"),
    Path("scripts/check_native_sbas_regression.py"),
    Path("scripts/browser_native_desktop_smoke.py"),
    PS_KERNEL_SOURCE,
    PS_NATIVE_ROOT / "CMakeLists.txt",
    PS_NATIVE_ROOT / "pskernels.h",
    PS_LICENSE,
    PS_NOTICE,
    PS_NATIVE_TEST,
)

FORBIDDEN_STALE_PATHS = (
    "third_party/psinsar/native",
    "tests/test_embedded_ps_native.py",
    "tests/test_embedded_s1_native_geometry.py",
    "tests/data/native_sbas_fernandina",
)
