"""Supervisor: singleton worker + dashboard. Never starts a WhatsApp session (the bridge owns it)."""
import signal
import socket
import sys
import threading

from agent import config, dashboard, llm
from agent.state import State
from agent.worker import Worker
from happyai import migrations


def main():
    cfg = config.load()
    lock = socket.socket()
    try:  # singleton: only one agent per machine may hold the lock port
        lock.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
        lock.bind(("127.0.0.1", cfg.lock_port))
    except OSError:
        print("Agent already running (lock port busy).")
        return 1

    try:  # never run on an un-migrated, too-new or tampered database
        problem = migrations.startup_check(cfg.state_db)
    except Exception as e:  # noqa: BLE001
        problem = f"cannot use the agent database: {e}"
    if problem:
        print(problem)
        return 3
    state = State(cfg.state_db)
    worker = Worker(cfg, state)
    token = dashboard.load_token(cfg.token_file)
    srv = dashboard.make_server(cfg, state, worker, token)
    stop = threading.Event()

    def shutdown(*_):
        stop.set()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    if not worker.bridge_healthy():
        print("WARNING: bridge not healthy; agent will draft but cannot send until it is.")
    if not cfg.model:
        print("WARNING: no model configured (set `model` in config.toml); generation is disabled.")
    llm.warm_async(cfg)  # load the model into memory now
    threading.Thread(target=worker.run, args=(stop,), daemon=True).start()
    print(f"Dashboard: http://127.0.0.1:{cfg.dashboard_port}/")  # never print the token: stdout goes to logs\agent.log
    try:
        srv.serve_forever()
    finally:
        stop.set()
        lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
