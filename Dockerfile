# Calibre-Blacksmith container image.
#
#   docker run -d -p 8083:8083 -v /path/to/config:/config -v /path/to/calibre/library:/books \
#       -e PUID=1000 -e PGID=1000 ghcr.io/<you>/calibre-blacksmith:latest
#
# Build args:
#   WITH_CALIBRE=true   also install calibre (calibredb / ebook-convert / calibre-debug).
#                       Not needed for EPUB email plugboards; needed for format conversion,
#                       embedding covers/metadata, MOBI/AZW3 plugboards and template functions.

FROM python:3.12-slim-bookworm

ARG WITH_CALIBRE=false

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CALIBRE_DBPATH=/config \
    QT_QPA_PLATFORM=offscreen

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        libxml2 libxslt1.1 libmagic1 imagemagick ghostscript unrar-free tini; \
    if [ "$WITH_CALIBRE" = "true" ]; then \
        apt-get install -y --no-install-recommends calibre xvfb; \
    fi; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app/calibre-blacksmith

COPY requirements.txt optional-requirements.txt ./
# compilers only for packages without a wheel on this CPU; removed again afterwards
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends build-essential; \
    pip install --no-cache-dir -r requirements.txt "jsonschema>=3.2.0,<4.30.0" "natsort>=2.2.0,<8.5.0"; \
    apt-get purge -y --auto-remove build-essential; \
    rm -rf /var/lib/apt/lists/*

COPY . .

# The built-in updater downloads *upstream* Calibre-Web over this install, which
# would silently remove Blacksmith's changes. Updates come from new images instead.
RUN sed -i 's/^UPDATER_AVAILABLE = True$/UPDATER_AVAILABLE = False/' cps/constants.py \
    && grep -q '^UPDATER_AVAILABLE = False$' cps/constants.py \
    && chmod +x docker/entrypoint.sh

EXPOSE 8083
VOLUME ["/config", "/books"]

ENTRYPOINT ["/usr/bin/tini", "--", "/app/calibre-blacksmith/docker/entrypoint.sh"]
CMD ["python", "/app/calibre-blacksmith/cps.py"]
