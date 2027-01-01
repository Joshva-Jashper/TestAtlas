import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import httpx
import pytest

from testatlas.deployment.proxy import ProxyPlan, render, unique_object


def plan(**changes):
    return ProxyPlan.model_validate(
        dict(
            hostname="localhost",
            certificate="/private/cert.pem",
            certificate_key="/private/key.pem",
            workers=[dict(owner_id=str(uuid4()), port=8766)],
            **changes,
        )
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"hostname": "a; include /secret"},
        {"hostname": "*.example"},
        {"hostname": "HTTPS://x"},
        {"certificate": "/private/a b"},
        {"certificate": "/private/../key"},
        {"certificate_key": "/private/cert.pem"},
        {"api_port": True},
        {"workers": []},
        {"workers": [{"owner_id": str(uuid4()), "port": 8000}]},
        {"workers": [{"owner_id": "bad", "port": 8766}]},
        {"listen_port": 8000},
    ],
)
def test_unsafe_proxy_plans_are_rejected(changes):
    data = plan().model_dump(mode="json")
    data.update(changes)
    with pytest.raises(ValueError):
        ProxyPlan.model_validate(data)


def test_duplicate_owners_ports_keys_and_routes_are_rejected():
    p = plan()
    d = p.model_dump(mode="json")
    d["workers"] *= 2
    with pytest.raises(ValueError):
        ProxyPlan.model_validate(d)
    with pytest.raises(ValueError):
        json.loads('{"hostname":"a","hostname":"b"}', object_pairs_hook=unique_object)
    text = render(p)
    assert "listen 127.0.0.1:8443 ssl" in text
    assert "location /workers/ { return 404; }" in text
    assert "proxy_next_upstream off;" in text and "proxy_request_buffering off;" in text


def test_cli_creates_private_output_once_and_masks_invalid_input(tmp_path):
    source = tmp_path / "plan.json"
    output = tmp_path / "review.conf"
    source.write_text(plan().model_dump_json())
    command = [
        sys.executable,
        "-m",
        "testatlas.deployment.proxy",
        "--plan",
        str(source),
        "--output",
        str(output),
    ]
    first = subprocess.run(command, capture_output=True, text=True)
    assert first.returncode == 0 and output.stat().st_mode & 0o777 == 0o600
    before = output.read_bytes()
    assert (
        subprocess.run(command, capture_output=True).returncode == 2
        and output.read_bytes() == before
    )
    source.write_text('{"private-secret":true}')
    failed = subprocess.run(command, capture_output=True, text=True)
    assert failed.returncode == 2 and "private-secret" not in failed.stderr
    source.write_bytes(b"x" * 65537)
    assert subprocess.run(command, capture_output=True).returncode == 2


def test_real_nginx_tls_routes_and_preserves_private_worker_protocol(tmp_path):
    nginx = os.environ.get("TESTATLAS_NGINX") or shutil.which("nginx")
    if not nginx:
        pytest.skip("nginx required for TLS proxy acceptance")
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.do_POST()

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            seen.append(
                (
                    self.server.server_port,
                    self.path,
                    self.headers.get("Authorization"),
                    self.headers.get("Cookie"),
                    body,
                )
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

    servers = [ThreadingHTTPServer(("127.0.0.1", 0), Handler) for _ in range(2)]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    listener.close()
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    owner = uuid4()
    p = ProxyPlan(
        hostname="localhost",
        listen_port=port,
        api_port=servers[0].server_port,
        certificate=str(cert),
        certificate_key=str(key),
        workers=[{"owner_id": owner, "port": servers[1].server_port}],
    )
    config = tmp_path / "nginx.conf"
    config.write_text(render(p))
    command = [nginx, "-p", str(tmp_path) + "/", "-c", str(config), "-e", "stderr"]
    subprocess.run([*command, "-t"], check=True, capture_output=True)
    process = subprocess.Popen(
        [*command, "-g", "daemon off;"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )
    try:
        import ssl

        context = ssl.create_default_context(cafile=str(cert))
        with httpx.Client(
            base_url=f"https://localhost:{port}", verify=context, trust_env=False, timeout=3
        ) as client:
            for _ in range(50):
                try:
                    response = client.get("/health/live")
                    break
                except httpx.ConnectError:
                    time.sleep(0.05)
            else:
                pytest.fail("TLS proxy did not start")
            assert response.status_code == 200
            route = f"/workers/{owner}/api/worker/v1/runs/example/executions"
            response = client.post(
                route,
                headers={"Authorization": "Bearer synthetic-token", "Cookie": "discard=synthetic"},
                json={"allow_execution": True},
            )
            assert response.status_code == 200
            assert seen[-1][0:4] == (
                servers[1].server_port,
                "/api/worker/v1/runs/example/executions",
                "Bearer synthetic-token",
                None,
            )
            assert json.loads(seen[-1][4]) == {"allow_execution": True}
            count = len(seen)
            assert client.get(f"/workers/{uuid4()}/api/worker/v1/status").status_code == 404
            assert len(seen) == count
            assert client.get("/", headers={"Host": "outside.example"}).status_code == 421
    finally:
        process.terminate()
        process.wait(timeout=10)
        for server in servers:
            server.shutdown()
            server.server_close()
