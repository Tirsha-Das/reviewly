# One image for both services: the api (default command) and the worker (see docker-compose.yml).
FROM python:3.12-slim

# git: the Fixer and test agent clone PR branches. docker CLI: they start sandbox containers
# through the host's Docker. gitleaks: the Security agent's secret scanner.
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
COPY --from=docker:27-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=zricethezav/gitleaks:v8.18.4 /usr/bin/gitleaks /usr/local/bin/gitleaks

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[tools]"

# The api runs as an unprivileged user; the worker overrides this (it needs the Docker socket).
RUN useradd --create-home --uid 10001 reviewly
USER reviewly
EXPOSE 8000
CMD ["uvicorn", "reviewly.app:app", "--host", "0.0.0.0", "--port", "8000"]
