"""Generate a local TLS proxy configuration for operator review; never activate it."""

import argparse
import json
import os
import re
from pathlib import Path, PurePosixPath
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator


class WorkerRoute(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    owner_id: UUID
    port: StrictInt = Field(ge=1024, le=65535)


class ProxyPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    hostname: str = Field(max_length=253)
    listen_port: StrictInt = Field(default=8443, ge=1, le=65535)
    api_port: StrictInt = Field(default=8000, ge=1024, le=65535)
    certificate: str
    certificate_key: str
    workers: tuple[WorkerRoute, ...] = Field(min_length=1, max_length=50)

    @field_validator("hostname")
    @classmethod
    def canonical_host(cls, value):
        if not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in value.split(".")
        ):
            raise ValueError("Use a canonical DNS hostname.")
        return value

    @field_validator("certificate", "certificate_key")
    @classmethod
    def safe_path(cls, value):
        path = PurePosixPath(value)
        if (
            not re.fullmatch(r"/[A-Za-z0-9_./-]+", value)
            or ".." in path.parts
            or str(path) != value
            or path == PurePosixPath("/")
        ):
            raise ValueError("Use an absolute normalized certificate path.")
        return value

    @model_validator(mode="after")
    def distinct_routes(self):
        ports = [self.api_port, self.listen_port, *(r.port for r in self.workers)]
        if len(set(ports)) != len(ports) or len({r.owner_id for r in self.workers}) != len(
            self.workers
        ):
            raise ValueError("Owners and listener/upstream ports must be distinct.")
        if self.certificate == self.certificate_key:
            raise ValueError("Certificate and private key paths must differ.")
        return self


def render(plan: ProxyPlan):
    origin = (
        "https://"
        + plan.hostname
        + ("" if plan.listen_port == 443 else ":" + str(plan.listen_port))
    )
    common = f'''proxy_http_version 1.1;
        proxy_set_header Host "{origin.removeprefix("https://")}";
        proxy_set_header Authorization $http_authorization;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header Connection "";
        proxy_request_buffering off;
        proxy_buffering off;
        proxy_ignore_headers X-Accel-Buffering;
        proxy_max_temp_file_size 0;
        proxy_cache off;
        proxy_next_upstream off;
        proxy_connect_timeout 5s;
        proxy_send_timeout 110s;
        proxy_read_timeout 110s;'''
    routes = []
    for worker in sorted(plan.workers, key=lambda w: str(w.owner_id)):
        routes.append(f"""location ^~ /workers/{worker.owner_id}/api/worker/v1/ {{
        client_max_body_size 256k;
        client_body_buffer_size 256k;
        proxy_set_header Cookie "";
        {common}
        proxy_pass http://127.0.0.1:{worker.port}/api/worker/v1/;
    }}""")
    return f'''# REVIEW ONLY. Not installed, activated or production-approved.
# Browser origin for Auth and every gateway: {origin}
# Run nginx with a dedicated private -p prefix; validate certificates/config first.
worker_processes 1;
pid nginx.pid;
error_log stderr warn;
events {{ worker_connections 128; }}
http {{
    access_log off;
    client_body_timeout 10s;
    client_header_timeout 10s;
    send_timeout 110s;
    client_body_temp_path body;
    proxy_temp_path proxy;
    fastcgi_temp_path fastcgi;
    uwsgi_temp_path uwsgi;
    scgi_temp_path scgi;
    server {{
    listen 127.0.0.1:{plan.listen_port} ssl default_server;
    server_name {plan.hostname};
    if ($host != "{plan.hostname}") {{ return 421; }}
    ssl_certificate {plan.certificate};
    ssl_certificate_key {plan.certificate_key};
    ssl_protocols TLSv1.2 TLSv1.3;
    {chr(10).join(routes)}
    location /workers/ {{ return 404; }}
    location / {{
        client_max_body_size 1m;
        {common}
        proxy_pass http://127.0.0.1:{plan.api_port};
    }}
    }}
}}
'''


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate configuration key.")
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description="Generate a review-only loopback TLS proxy config")
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        with args.plan.open("rb") as source:
            raw = source.read(65537)
        if len(raw) > 65536:
            raise ValueError()
        plan = ProxyPlan.model_validate(json.loads(raw, object_pairs_hook=unique_object))
        content = render(plan).encode()
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as target:
            target.write(content)
    except (ValueError, OSError):
        parser.exit(
            2,
            "Configuration invalid or output exists. No activation performed.\n",
        )
    print("Created review-only proxy configuration. Validate and review before activation.")


if __name__ == "__main__":
    main()
