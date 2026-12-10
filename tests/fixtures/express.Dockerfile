# Controlled CI cache builder only. Untrusted application execution stays offline.
FROM node:22-bookworm-slim
WORKDIR /opt/testatlas/express-fixture
COPY express-package.json package.json
RUN npm install --package-lock-only --ignore-scripts --no-audit --no-fund \
      --cache /opt/testatlas/npm-cache \
    && npm ci --ignore-scripts --no-audit --no-fund --cache /opt/testatlas/npm-cache \
    && rm -rf node_modules \
    && chmod -R a+rX /opt/testatlas
WORKDIR /workspace
