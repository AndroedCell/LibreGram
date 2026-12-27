"""Native console bundle. Run inside the build environment."""

from PyInstaller.__main__ import run

run(
    [
        "--clean",
        "--noconfirm",
        "--onefile",
        "--console",
        "--name",
        "libregram",
        "--collect-all",
        "textual",
        "--collect-all",
        "textual_image",
        "--copy-metadata",
        "textual",
        "--collect-data",
        "libregram",
        "--collect-submodules",
        "rich._unicode_data",
        "--exclude-module",
        "pytest",
        "libregram/__main__.py",
    ]
)
