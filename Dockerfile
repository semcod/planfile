# Planfile CI/CD Runner Docker Image
# uv 0.11.28, Rust 1.83 (bookworm), and Python 3.12.14 are selected by immutable
# multi-platform manifest digests. Keep the human-readable versions in comments only.
FROM ghcr.io/astral-sh/uv@sha256:0f36cb9361a3346885ca3677e3767016687b5a170c1a6b88465ec14aefec90aa AS uv
FROM rust@sha256:540c902e99c384163b688bbd8b5b8520e94e7731b27f7bd0eaa56ae1960627ab AS native-builder

COPY --from=uv /uv /uvx /bin/
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY packages/planfile-native/ ./packages/planfile-native/
RUN uvx --from "maturin==1.8.3" maturin build --release --locked \
    --interpreter /usr/bin/python3 \
    --manifest-path /src/packages/planfile-native/Cargo.toml \
    --out /wheels

FROM python@sha256:782412e85d0f0984994c290652577d4018aff08145c85b262bb63dc0c7522254 AS runtime

COPY --from=uv /uv /uvx /bin/

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    jq \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /app

# Install the local package and all runner integrations from the committed,
# hash-bearing lockfile. Frozen mode refuses to resolve or rewrite anything.
COPY pyproject.toml uv.lock README.md ./
COPY planfile/ ./planfile/
RUN uv sync --frozen --no-dev --extra all --no-editable
COPY --from=native-builder /wheels /tmp/native-wheels
RUN /app/.venv/bin/python -c "import glob, pathlib, shutil, sysconfig, zipfile; plat = pathlib.Path(sysconfig.get_path('platlib')); wheels = sorted(glob.glob('/tmp/native-wheels/planfile_native-*.whl')); assert len(wheels) == 1, wheels; zipfile.ZipFile(wheels[0]).extractall(plat); shutil.rmtree('/tmp/native-wheels')"

# Copy entrypoint script
COPY scripts/docker-entrypoint.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# Create directories
RUN mkdir -p /workspace /app/results

# Set environment variables
ENV PYTHONPATH=/app
ENV WORKSPACE=/workspace
ENV RESULTS_DIR=/app/results
ENV VIRTUAL_ENV=/app/.venv
ENV PATH="/app/.venv/bin:${PATH}"

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD planfile --version || exit 1

# Entry point
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["auto", "loop"]
