# Name the exact version, so a Python change is a decision and not a surprise during a deploy.
FROM python:3.14.11-slim-trixie AS runtime-base

# Render reuses build steps that did not change, which would keep old security fixes. Its commit
# number changes this step, so every new commit installs the current ones.
ARG RENDER_GIT_COMMIT=local
RUN echo "Installing system security fixes for ${RENDER_GIT_COMMIT}" \
    && apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

FROM runtime-base AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PENNY_SKIP_DOTENV=1
WORKDIR /app

COPY requirements.txt requirements-production.txt ./
# Pip and its vendored tooling are needed only while installing runtime dependencies.
RUN pip install --no-cache-dir -r requirements-production.txt \
    && python -m pip uninstall --yes pip \
    && useradd --create-home --uid 10001 penny
# These files stay owned by root, so the running app cannot change its own code.
COPY app ./app
COPY config ./config
COPY manage.py gunicorn.conf.py ./
USER penny
EXPOSE 8000
CMD ["gunicorn", "--config", "gunicorn.conf.py", "config.wsgi:application"]
