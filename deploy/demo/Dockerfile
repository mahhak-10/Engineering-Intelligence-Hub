FROM node@sha256:fc3d17e5f2086c620cceb5410af6a7b1e44e6e3079865fbd991101784c896fe6 AS frontend
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
COPY deploy/demo/passages.csv /deploy/demo/passages.csv
ENV NEXT_TELEMETRY_DISABLED=1 EIH_DEMO_MODE=1
RUN npm run build

FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 EIH_DEMO_MODE=1 NEXT_TELEMETRY_DISABLED=1 NODE_ENV=production \
    EIH_MODEL_PATH=/app/assets/model.onnx EIH_TOKENIZER_PATH=/app/assets/tokenizer.json
COPY deploy/demo/requirements-linux.txt /app/deploy/demo/
RUN python -m pip install --no-cache-dir pip==26.2.0 && python -m pip install --no-cache-dir --only-binary=:all: -r deploy/demo/requirements-linux.txt && python -m pip check
COPY deploy/demo/assets.py deploy/demo/passages.csv deploy/demo/start.sh /app/deploy/demo/
RUN python -m deploy.demo.assets && chmod 0444 /app/assets/* && sed -i 's/\r$//' deploy/demo/start.sh
COPY backend/ /app/backend/
COPY evaluation/ /app/evaluation/
COPY --from=frontend /usr/local/bin/node /usr/local/bin/node
COPY --from=frontend /web/.next/standalone /app/web/
COPY --from=frontend /web/.next/static /app/web/.next/static
# Remove package installation tooling from the runtime image.
RUN python -m pip check && python -m pip uninstall -y pip && rm -rf /usr/local/lib/python3.12/ensurepip

USER 65534:65534
EXPOSE 10000
CMD ["bash", "/app/deploy/demo/start.sh"]
