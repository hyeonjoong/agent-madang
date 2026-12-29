import socket
import threading
import time

import pytest


class FakeClock:
    """A clock tests can move by hand."""

    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock():
    return FakeClock()


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def live_server():
    """A real uvicorn server on a free local port. Yields (base_url, hub)."""
    uvicorn = pytest.importorskip("uvicorn")
    pytest.importorskip("fastapi")
    from madang.hub import Hub, HubConfig
    from madang.server import create_app

    hub = Hub(HubConfig(default_turn_timeout=30.0))
    port = _free_port()
    config = uvicorn.Config(create_app(hub=hub, tick_interval=0.2), host="127.0.0.1", port=port,
                            log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("test server did not start")
        time.sleep(0.02)
    try:
        yield "http://127.0.0.1:%d" % port, hub
    finally:
        server.should_exit = True
        thread.join(timeout=10)
