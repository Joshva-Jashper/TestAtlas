# Controlled CI fixture image only. Production uses an approved, digest-pinned build process.
FROM mcr.microsoft.com/playwright/python:v1.64.1-noble
RUN pip install --no-cache-dir playwright==1.64.1 pytest==8.4.2
