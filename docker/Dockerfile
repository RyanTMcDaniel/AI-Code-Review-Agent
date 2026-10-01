# Sandbox image: the environment untrusted repo code runs in.
#
# Layers: each instruction is a read-only filesystem layer stacked on the one
# below. Stage 1 has pip, wheels and caches; stage 2 copies out only the
# installed packages, so none of the build tooling ships in the final image.
#
# Holds NO secrets and no agent code. The agent stays on the trusted side.

FROM python:3.12-slim AS build
RUN pip install --no-cache-dir --prefix=/install pytest==8.4.2

FROM python:3.12-slim
COPY --from=build /install /usr/local
# Fixed non-root uid; runner.py also forces --user 10001:10001.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin sandbox
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp
USER 10001:10001
WORKDIR /repo
