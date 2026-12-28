"""Debian packages of the built image on both platforms (ASS-40, PLT-36-A4).

Reads the package database of the last `make image-build` (dist/images, or
IMAGE_OUT) for each platform of docker/images.toml; nothing runs in a
container. Run with `make test-image-packages` after `make image-build`.
A missing build fails the test instead of skipping it.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import release_images as ri

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(os.environ.get("IMAGE_OUT", str(ROOT / "dist" / "images")))
CONFIG = ri.load_config(ROOT)
(IMAGE,) = CONFIG.images
# CVE-2026-124851 (libzstd1), CVE-2026-85091 (zlib1g) and CVE-2026-107494 and
# CVE-2026-124709 (libssl3t64, openssl, openssl-provider-legacy) and
# CVE-2026-136270 (glibc: libc6, libc-bin) and CVE-2026-150246 (passwd,
# login.defs): the first fixed versions of Debian 13.
FIXED = {
    "libzstd1": "1.5.7+dfsg-1+deb13u1",
    "zlib1g": "1:1.3.dfsg+really1.3.1-1+deb13u1",
    "libssl3t64": "3.5.10-1~deb13u1",
    "openssl": "3.5.10-1~deb13u1",
    "openssl-provider-legacy": "3.5.10-1~deb13u1",
    "libc6": "2.41-12+deb13u6",
    "libc-bin": "2.41-12+deb13u6",
    "passwd": "1:4.17.5-0+deb13u1",
    "login.defs": "1:4.17.5-0+deb13u1",
}

pytestmark = [pytest.mark.image, pytest.mark.req("OP-01", "OP-10")]


@pytest.mark.parametrize("platform", CONFIG.platforms)
def test_the_built_image_carries_the_fixed_debian_packages(platform: str) -> None:
    layout = OUT if OUT.is_absolute() else ROOT / OUT
    layout = layout / f"{IMAGE.short}.{platform.split('/', 1)[1]}"
    assert (layout / "index.json").is_file(), (
        f"no build for {platform} in {layout}: make image-build"
    )
    installed = ri.image_packages(layout)
    for name, fixed in FIXED.items():
        assert name in installed, name
        assert ri.debian_compare(installed[name], fixed) >= 0, (platform, name, installed[name])
