FROM python:3.15-slim

WORKDIR /app

# Runtime dependencies only, pinned by the lock — pytest, ruff and mypy
# belong in the gate, not in the image that runs in production. The door reads
# no config file: everything about what an agent may do is a person's decision,
# kept in the door's own ledger.
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -c requirements.lock \
      "$(grep -E '^fastapi' requirements.txt)" \
      "$(grep -E '^uvicorn' requirements.txt)" \
      "$(grep -E '^aiosqlite' requirements.txt)" \
      "$(grep -E '^httpx' requirements.txt)"

COPY hookstack/ hookstack/

ENV HOOKSTACK_HOST=0.0.0.0 \
    HOOKSTACK_PORT=8400 \
    HOOKSTACK_DB=/data/hookstack.db

# The ledger lives here — agents, their grants, every act, every hand-over.
# Without a mount it is a fresh memory on every restart, and every token made
# before it stops working.
VOLUME ["/data"]
EXPOSE 8400

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8400/healthz').read()"]

# No argument is `serve`: the command line and the server are one module.
CMD ["python", "-m", "hookstack"]
