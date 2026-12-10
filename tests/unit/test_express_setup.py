import json
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_preflight_backend import profiles as profiles
from test_sandbox_contracts import policy

from testatlas.domain.setup import ExpressSetupDeclaration, SetupSnapshot
from testatlas.sandbox.contracts import SandboxLimits, SandboxRunRequest, build_sandbox_run_request
from testatlas.services.setup_inference import infer_repository_setup


def snapshot(**changes):
    return SetupSnapshot(
        **{
            "commit_sha": "a" * 40,
            "root_files": frozenset(
                {"package.json", "package-lock.json", ".nvmrc", "testatlas.setup.json"}
            ),
            "package_json": json.dumps(
                {
                    "dependencies": {"express": "5.1.0"},
                    "scripts": {"start": "node server.cjs", "build": "node build.cjs"},
                }
            ),
            "nvmrc": "22.0.0",
            "setup_config": json.dumps(
                {
                    "version": 1,
                    "profile": "node-npm-express",
                    "port": 3000,
                    "health_check_path": "/health",
                }
            ),
            **changes,
        }
    )


def request(plan):
    return build_sandbox_run_request(
        run_id=uuid4(),
        repository="example/app",
        setup_plan=plan,
        security=policy(),
        limits=SandboxLimits(),
    )


def test_express_setup_and_request_require_pinned_readiness_and_script_evidence():
    plan = infer_repository_setup(snapshot())
    assert plan.status == "ready" and plan.profile == "node-npm-express"
    assert plan.port == 3000 and plan.health_check_path == "/health" and not plan.blockers
    result = request(plan)
    assert result.profile == "node-npm-express" and result.health_check_path == "/health"
    assert [step.argv for step in result.steps] == [
        ("npm", "ci"),
        ("npm", "run", "build"),
        ("npm", "run", "start"),
    ]
    for field in (
        "profile",
        "port",
        "health_check_path",
        "framework",
        "runtime_version",
        "start_command",
    ):
        with pytest.raises(ValueError):
            request(
                plan.model_copy(
                    update={
                        "evidence": tuple(item for item in plan.evidence if item.field != field)
                    }
                )
            )
    with pytest.raises(ValueError):
        request(plan.model_copy(update={"port": 4000}))
    with pytest.raises(ValueError):
        request(plan.model_copy(update={"health_check_path": "/other"}))
    data = result.model_dump()
    data["profile"] = "node-npm-vite"
    with pytest.raises(ValidationError):
        SandboxRunRequest.model_validate(data)


@pytest.mark.parametrize(
    "changes",
    [
        {"port": True},
        {"port": "3000"},
        {"port": 0},
        {"port": 65536},
        {"version": True},
        {"version": 2},
        {"profile": "arbitrary"},
        {"health_check_path": "https://outside.test"},
        {"health_check_path": "//outside.test"},
        {"health_check_path": "/../health"},
        {"health_check_path": "/%2fhealth"},
        {"health_check_path": "/health?token=secret"},
        {"health_check_path": "/health#part"},
        {"health_check_path": "/health';process.exit(0)//"},
        {"command": "curl outside.test"},
        {"environment": {"TOKEN": "private"}},
    ],
)
def test_setup_declaration_rejects_unsafe_or_unsupported_overrides(changes):
    body = {
        "version": 1,
        "profile": "node-npm-express",
        "port": 3000,
        "health_check_path": "/health",
        **changes,
    }
    with pytest.raises(ValidationError):
        ExpressSetupDeclaration.model_validate(body)
    plan = infer_repository_setup(snapshot(setup_config=json.dumps(body)))
    assert plan.status == "needs_review" and not plan.port
    assert any("invalid" in blocker for blocker in plan.blockers)


def test_missing_conflicting_or_unavailable_prerequisites_never_become_ready():
    for changes in (
        {"setup_config": None},
        {"setup_config": "{"},
        {"setup_config": "x" * 4097},
        {
            "setup_config": (
                '{"version":1,"profile":"node-npm-express",'
                '"port":3000,"port":4000,"health_check_path":"/health"}'
            ),
        },
        {"root_files": frozenset({"package.json", "package-lock.json", ".nvmrc"})},
        {"nvmrc": "22"},
        {"unreadable_files": ("testatlas.setup.json",)},
        {"root_files": frozenset({"package.json", ".nvmrc", "testatlas.setup.json"})},
    ):
        plan = infer_repository_setup(snapshot(**changes))
        assert plan.status != "ready" and plan.blockers
        with pytest.raises(ValueError):
            request(plan)
    manifest = json.loads(snapshot().package_json)
    manifest["devDependencies"] = {"vite": "8.0.0"}
    mixed = infer_repository_setup(
        snapshot(
            package_json=json.dumps(manifest),
            vite_config_path="vite.config.js",
            vite_config="server:{port:3000}",
        )
    )
    assert mixed.status == "unsupported" and any("Mixed" in message for message in mixed.blockers)
    manifest.pop("dependencies")
    assert (
        infer_repository_setup(snapshot(package_json=json.dumps(manifest))).status == "unsupported"
    )


def test_dev_dependency_and_optional_build_work_without_loosening_network_policy():
    manifest = {"devDependencies": {"express": "5.1.0"}, "scripts": {"start": "node server.cjs"}}
    plan = infer_repository_setup(snapshot(package_json=json.dumps(manifest)))
    assert plan.status == "ready" and plan.build_command is None
    result = request(plan)
    assert len(result.steps) == 2 and result.security.network_egress == "deny_all"
    pinned = policy(image_ref="localhost:5000/testatlas/express@sha256:" + "a" * 64)
    assert "localhost:5000" in pinned.image_ref
    with pytest.raises(ValidationError):
        policy(image_ref="localhost:5000/testatlas/express:latest")


@pytest.mark.asyncio
async def test_express_backend_uses_declared_loopback_path_and_fixed_port_environment(profiles):
    from test_preflight_backend import FakeDocker, archive_for, request_for

    from testatlas.sandbox.docker_setup import DockerSetupBackend
    from testatlas.sandbox.source import normalize_archive

    base = request_for(profiles)
    req = SandboxRunRequest.model_validate(
        {**base.model_dump(), "profile": "node-npm-express", "health_check_path": "/health"}
    )
    cli = FakeDocker()
    backend = DockerSetupBackend(profiles, cli)

    async def phase(name):
        pass

    await backend.prepare(req, normalize_archive(archive_for(req), req), phase)
    created = next(args for args, _ in cli.calls if args[0] == "create")
    assert "PORT=3000" in created and "--network=none" in created
    probes = [args[-1] for args, _ in cli.calls if "http.get" in args[-1]]
    assert probes and all('path:"/health"' in probe and "127.0.0.1" in probe for probe in probes)
