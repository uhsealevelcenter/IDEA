# The unified upstream image includes Postgres support. Pin the multi-platform
# image so incident recovery builds use the same upstream bytes on each host.
ARG LITELLM_IMAGE=ghcr.io/berriai/litellm:v1.116.0@sha256:3da50b8ad7c69c7188b1da1bde3c42f0b60d87abdf4d931a374e916dfc041c31
FROM ${LITELLM_IMAGE}

ARG LITELLM_IMAGE

# Set the working directory to /app
WORKDIR /app

# Production environment variables
ENV LITELLM_MODE="PRODUCTION"
ENV LITELLM_LOG=INFO

LABEL litellm.upstream-image="${LITELLM_IMAGE}"

# Copy the configuration file into the container at /app - also
# bind-mounted read-only over this in docker-compose.yml so it can be
# edited without a rebuild.
USER root
COPY litellm_config.yaml .
RUN chmod 0644 /app/litellm_config.yaml
USER nonroot

# Expose the necessary port
EXPOSE 8080

# Healthcheck
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health/liveliness', timeout=5).read()"

# Production CMD with auto-scaled workers based on CPU count
CMD ["--port", "8080", "--config", "litellm_config.yaml"]
