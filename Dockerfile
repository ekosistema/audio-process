# Minimal image: audioprocess + ffmpeg, running as an unprivileged user.
# Base image pinned by digest (Dependabot keeps it up to date).
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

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
