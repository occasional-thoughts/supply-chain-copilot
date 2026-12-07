# One image for both services (the Copilot API and the mock ERP); the command chooses which.
#   docker build -t copilot .                      the run-time image: only requirements-api.txt
#   docker build --target test -t copilot-test .   adds the full development requirements and the tests
FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src:/app \
    HOST=0.0.0.0
WORKDIR /app

COPY requirements-api.txt .
RUN pip install -r requirements-api.txt

COPY src ./src
COPY mock_erp ./mock_erp
COPY migrations ./migrations
COPY alembic.ini ./
COPY scripts/create_user.py ./scripts/create_user.py

# Do not run as root: a bug in the service should not be a bug in the container.
RUN useradd --system --uid 10001 --no-create-home app && mkdir -p /app/data && chown app /app/data
USER app
EXPOSE 8000 8100
CMD ["python", "-m", "copilot.serve", "api"]


FROM runtime AS test
USER root
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY tests ./tests
COPY evals ./evals
COPY scripts ./scripts
COPY pyproject.toml ./
COPY .env.example ./
COPY .gitignore ./
RUN chown -R app /app
USER app
CMD ["python", "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"]
