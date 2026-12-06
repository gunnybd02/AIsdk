# syntax=docker/dockerfile:1
# The AIsdk gateway as a service. Build from the repository root:
#   docker build -f docker/gateway.Dockerfile -t aisdk-gateway .
# Run it with a configuration folder and a data folder (see docs/quickstart.md):
#   docker run --rm -p 127.0.0.1:8787:8787 -e OPENROUTER_API_KEY \
#     -v "$PWD/examples/docker:/config:ro" -v "$PWD/.aisdk:/data" aisdk-gateway
# The key comes from the environment at run time; nothing secret is built into the image. Behind a proxy that re-signs TLS,
# give its CA bundle as a build secret (used by pip only, never kept in the image):
#   docker build --secret id=ca_bundle,src=/path/to/ca.pem -f docker/gateway.Dockerfile -t aisdk-gateway .
ARG BASE=python:3.13-slim
FROM ${BASE}

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY pyproject.toml README.md LICENSE.txt ./
COPY src ./src
RUN --mount=type=secret,id=ca_bundle,required=false \
    if [ -f /run/secrets/ca_bundle ]; then export PIP_CERT=/run/secrets/ca_bundle; fi \
    && pip install . \
    && useradd --create-home --uid 10001 aisdk \
    && mkdir -p /config /data \
    && chown aisdk /data

USER aisdk
WORKDIR /data
EXPOSE 8787
ENTRYPOINT ["aisdk", "gateway", "serve", "--config", "/config/gateway.toml"]
