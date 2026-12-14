# Minimal image: audioprocess + ffmpeg, running as an unprivileged user.
# Base image pinned by digest (Dependabot keeps it up to date).
FROM python:3.15-slim-bookworm@sha256:703fe652e2a2e47adbeaad9e7513221004a80f013c7c2e01a5ddccf2854c43cc

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app

WORKDIR /build
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf /build

USER app
# Mount the folder to process here:  docker run --rm -v "$PWD:/data" audioprocess fade /data
WORKDIR /data
ENTRYPOINT ["audioprocess"]
CMD ["--help"]
