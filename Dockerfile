FROM python:3.13-slim-bookworm

# libfuse 2 also works with the older kernels on NASes.
RUN apt-get update \
 && apt-get install -y --no-install-recommends flac fuse libfuse2 \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir --root-user-action=ignore mfusepy==3.2.0

ENV FUSE_LIBRARY_NAME=fuse PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY discfs /app/discfs

ENTRYPOINT ["python", "-m", "discfs"]
CMD ["mount", "/discs", "/shelf/CDs", "--index", "/state/index.json", "--fixes", "/state/fixes.toml"]
