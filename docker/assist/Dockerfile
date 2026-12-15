# One image for the services of the assistant (OP-01): assist-api, assist-core,
# assist-gate, assist-reader, assist-timer and the one-shot steps; the container picks the
# service by argument.
#
#   make image-build     both platforms, as an OCI archive under dist/images (docs/images.md)
#
# The base is pinned by tag and digest, dependencies install only with their
# hashes from the lockfile, and the build reads the inputs of docker/images.toml
# only (make check-images). The build is repeatable: the release build fixes
# every file time (SOURCE_DATE_EPOCH, rewrite-timestamp), so byte code is written
# as hash-based files that stay valid whatever the file times are and need no
# write access at run time.
#
# Only two steps reach the network: the dependency step, and only the package
# index; it waits for a slow index and asks again (--timeout, --retries); and
# the apt step of the security fixes, and only the Debian security archive.
# Every other step runs without network (make check-images).
FROM python:3.12.16-slim-trixie@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS service

ARG VERSION=0.0.0
ARG SOURCE_DATE_EPOCH=0
LABEL org.opencontainers.image.title="papaia-assist" \
      org.opencontainers.image.description="papaia Assist: assist-api, assist-core, assist-gate, assist-reader and the one-shot steps" \
      org.opencontainers.image.vendor="Fidonis GmbH" \
      org.opencontainers.image.source="https://github.com/Fidonis/papaia-assist" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.base.name="docker.io/library/python:3.12.16-slim-trixie" \
      org.opencontainers.image.base.digest="sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b" \
      de.fidonis.platform-kit="0.1.0"

# ASSIST_BUILD=release: the test clock of the due service stops the start (ASS-14-A4).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ASSIST_BUILD=release \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Security fixes the pinned base does not carry yet: CVE-2026-124851 (libzstd1),
# CVE-2026-85091 (zlib1g), CVE-2026-107494 and CVE-2026-124709 (libssl3t64,
# openssl, openssl-provider-legacy) and CVE-2026-136270 (glibc: libc6, libc-bin).
# The step upgrades exactly these packages to the fixed versions, from the Debian
# security archive only and checked with the archive keyring of the base; lists
# and logs leave the image, so the build stays repeatable. It goes once the digest
# of the base tag carries all fixes (docs/images.md); `make image-scan` checks the
# versions in both platforms.
RUN printf '%s\n' 'Types: deb' 'URIs: http://deb.debian.org/debian-security' \
        'Suites: trixie-security' 'Components: main' \
        'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \
        > /tmp/debian-security.sources \
    && apt-get update -o Dir::Etc::SourceList=/tmp/debian-security.sources \
        -o Dir::Etc::SourceParts=/dev/null \
    && apt-get install --yes --no-install-recommends --only-upgrade \
        -o Dir::Etc::SourceList=/tmp/debian-security.sources -o Dir::Etc::SourceParts=/dev/null \
        libzstd1=1.5.7+dfsg-1+deb13u1 zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1 \
        libssl3t64=3.5.10-1~deb13u1 openssl=3.5.10-1~deb13u1 \
        openssl-provider-legacy=3.5.10-1~deb13u1 \
        libc6=2.41-12+deb13u6 libc-bin=2.41-12+deb13u6 \
    && rm -rf /tmp/debian-security.sources /var/lib/apt/lists/* /var/log/apt/* /var/log/dpkg.log \
        /var/cache/ldconfig/aux-cache

# /keys is the mount point of the gate's key volume: a fresh named volume takes
# this owner and mode, so the one-shot key step (uid 10001) can write the key.
# /client-keys/gate holds the key pair of the gate (private_key_jwt): 0755 so
# that the publish step, root without capabilities, reads the public set next to
# the key; the key itself is 0600. The key folder of assist-api is no folder of
# the image: Docker gives an empty volume the owner of the image's folder again
# at every mount, and assist-writer-init hands it to the account assist-api runs as.
# The account dates follow SOURCE_DATE_EPOCH; --no-log-init writes no login records.
RUN --network=none useradd --system --no-log-init --uid 10001 --no-create-home --shell /usr/sbin/nologin assist \
    && mkdir -p /keys && chown 10001:10001 /keys && chmod 0700 /keys \
    && mkdir -p /client-keys/gate \
    && chown 10001:10001 /client-keys/gate \
    && chmod 0755 /client-keys/gate

WORKDIR /srv
COPY docker/assist/requirements.txt /srv/requirements.txt
# papaia-kit has no package index yet: its wheel comes from the repository with
# the hash of the lockfile (kit.lock, ADR 0045).
COPY vendor/papaia-kit/0.1.0 /srv/vendor/papaia-kit/0.1.0
RUN pip install --require-hashes --no-deps --no-compile \
        --index-url https://pypi.org/simple --timeout 60 --retries 10 \
        -r /srv/requirements.txt \
    && rm -rf /srv/vendor /srv/requirements.txt \
    && python -m compileall -q -j 1 --invalidation-mode unchecked-hash /usr/local/lib/python3.12/site-packages
COPY src/app /srv/app
RUN --network=none python -m compileall -q -j 1 --invalidation-mode unchecked-hash /srv/app

USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=5s --timeout=3s --retries=12 \
  CMD ["python", "-c", "import socket; socket.create_connection(('127.0.0.1', 8080), 2).close()"]
ENTRYPOINT ["python", "-m", "app.services.main"]
