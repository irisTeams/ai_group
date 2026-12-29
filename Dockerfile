FROM node:24-bookworm-slim AS ui
WORKDIR /ui
COPY packages/workspace/package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY packages/workspace/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
WORKDIR /opt/ai-group
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    AI_GROUP_SKIP_ENV=1 \
    TIKTOKEN_CACHE_DIR=/opt/ai-group/token-cache
COPY packages/engine/constraints-linux.txt packages/engine/requirements*.txt ./packages/engine/
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --disable-pip-version-check --only-binary=:all: \
        -c packages/engine/constraints-linux.txt -r packages/engine/requirements-web.txt \
    && python -m pip check
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
RUN groupadd --gid 10001 aigroup && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /data aigroup \
    && install -d -m 0700 -o aigroup -g aigroup /data
COPY LICENSE THIRD_PARTY_NOTICES.md ./
COPY packages/engine/app ./packages/engine/app
COPY apps/web/ ./apps/web/
COPY --from=ui /ui/dist ./packages/workspace/dist
USER 10001:10001
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=8s --start-period=45s --start-interval=3s --retries=3 \
    CMD ["python", "-m", "apps.web.container", "healthcheck"]
CMD ["python", "-m", "apps.web.container"]
