# Kodoku's front door: the raised apps, working, for anyone with the link.
# Builds are off here: a build spends money on a model and runs for hours (see the README to build locally).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv/kodoku

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install .

# Every raised app side by side: the crisis app from app/, and each later one from apps/.
COPY app ./apps/crisis-response
COPY apps ./apps
COPY jar ./jar

RUN useradd --create-home --uid 10001 kodoku && chown -R kodoku /srv/kodoku/apps
USER kodoku

# KODOKU_PUBLIC_DEMO=1: no sign-in; records are made up and last until the server restarts.
ENV KODOKU_PUBLIC_DEMO=1 PORT=10000
EXPOSE 10000
CMD ["sh", "-c", "kodoku hub apps --host 0.0.0.0 --port ${PORT}"]
