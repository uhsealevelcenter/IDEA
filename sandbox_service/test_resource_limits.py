import asyncio
import os
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from msb_sandbox import MicrosandboxTerminal, WORKSPACE_INIT_COMMAND, _positive_int_env


class ResourceLimitConfigurationTests(unittest.TestCase):
    def setUp(self):
        guard = patch("msb_sandbox.require_native_pid_guard")
        guard.start()
        self.addCleanup(guard.stop)

    def test_positive_integer_environment_setting(self):
        with patch.dict(os.environ, {"SANDBOX_TEST_LIMIT": "2048"}):
            self.assertEqual(
                _positive_int_env("SANDBOX_TEST_LIMIT", 1),
                2048,
            )

    def test_positive_integer_environment_setting_uses_default(self):
        for environment in ({}, {"SANDBOX_TEST_LIMIT": ""}):
            with self.subTest(environment=environment):
                with patch.dict(os.environ, environment, clear=True):
                    self.assertEqual(
                        _positive_int_env("SANDBOX_TEST_LIMIT", 4096),
                        4096,
                    )

    def test_invalid_resource_settings_fail_clearly(self):
        for raw_value in ("0", "-1", "not-a-number"):
            with self.subTest(raw_value=raw_value):
                with patch.dict(
                    os.environ,
                    {"SANDBOX_TEST_LIMIT": raw_value},
                ):
                    with self.assertRaisesRegex(
                        ValueError,
                        "SANDBOX_TEST_LIMIT must be a positive integer",
                    ):
                        _positive_int_env("SANDBOX_TEST_LIMIT", 1)

    def test_new_sandbox_receives_cpu_memory_and_disk_limits(self):
        calls = []

        class SandboxNotFoundError(Exception):
            pass

        class FakeImage:
            @staticmethod
            def oci(reference, *, upper_size_mib):
                return {
                    "reference": reference,
                    "upper_size_mib": upper_size_mib,
                }

        class FakeHandle:
            async def shell(self, command):
                calls.append(command)
                return types.SimpleNamespace(exit_code=0, stderr_text="")

        handle = FakeHandle()

        class FakeSandbox:
            @staticmethod
            async def get(_name):
                raise SandboxNotFoundError

            @staticmethod
            async def create(name, **kwargs):
                calls.append((name, kwargs))
                return handle

        microsandbox = types.ModuleType("microsandbox")
        microsandbox.Image = FakeImage
        microsandbox.Sandbox = FakeSandbox
        errors = types.ModuleType("microsandbox.errors")
        errors.SandboxNotFoundError = SandboxNotFoundError
        errors.SandboxStillRunningError = type("SandboxStillRunningError", (Exception,), {})

        terminal = MicrosandboxTerminal.__new__(MicrosandboxTerminal)
        terminal.session_id = "resource-test"
        terminal.image = "registry.example/idea:immutable"
        terminal.cpus = 2
        terminal.memory = 4096
        terminal.disk_mb = 10240
        terminal.idle_timeout = 1800
        terminal.max_duration = None
        terminal.shared_data_host_path = ""
        terminal.labels = {}
        terminal._run = lambda factory: asyncio.run(factory())

        with patch.dict(
            sys.modules,
            {
                "microsandbox": microsandbox,
                "microsandbox.errors": errors,
            },
        ):
            terminal._connect_or_create()

        self.assertIs(terminal._sandbox, handle)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1], WORKSPACE_INIT_COMMAND)
        name, kwargs = calls[0]
        self.assertEqual(name, "resource-test")
        self.assertNotIn("labels", kwargs)
        self.assertEqual(kwargs["cpus"], 2)
        self.assertEqual(kwargs["memory"], 4096)
        self.assertEqual(
            kwargs["image"],
            {
                "reference": "registry.example/idea:immutable",
                "upper_size_mib": 10240,
            },
        )

    def test_existing_sandbox_is_reconnected_without_reprovisioning(self):
        calls = []

        class SandboxNotFoundError(Exception):
            pass

        class ExistingSandbox:
            status = "running"

            async def refresh(self):
                return None

            async def connect(self):
                return self

            async def shell(self, command):
                calls.append(command)
                return types.SimpleNamespace(exit_code=0, stderr_text="")

        handle = ExistingSandbox()

        class FakeImage:
            @staticmethod
            def oci(*_args, **_kwargs):
                raise AssertionError("existing sandbox must not rebuild its disk")

        class FakeSandbox:
            @staticmethod
            async def get(_name):
                return handle

            @staticmethod
            async def create(*_args, **_kwargs):
                raise AssertionError("existing sandbox must not be recreated")

        microsandbox = types.ModuleType("microsandbox")
        microsandbox.Image = FakeImage
        microsandbox.Sandbox = FakeSandbox
        errors = types.ModuleType("microsandbox.errors")
        errors.SandboxNotFoundError = SandboxNotFoundError
        errors.SandboxStillRunningError = type("SandboxStillRunningError", (Exception,), {})

        terminal = MicrosandboxTerminal.__new__(MicrosandboxTerminal)
        terminal.session_id = "existing-resource-test"
        terminal._run = lambda factory: asyncio.run(factory())

        with patch.dict(
            sys.modules,
            {
                "microsandbox": microsandbox,
                "microsandbox.errors": errors,
            },
        ):
            terminal._connect_or_create()

        self.assertIs(terminal._sandbox, handle)
        self.assertEqual(calls, [WORKSPACE_INIT_COMMAND])

    def test_existing_stopped_sandbox_is_initialized_after_resume(self):
        calls = []

        class ExistingSandbox:
            status = "stopped"

            async def refresh(self):
                return None

        class ResumedSandbox:
            async def shell(self, command):
                calls.append(command)
                return types.SimpleNamespace(exit_code=0, stderr_text="")

        handle = ResumedSandbox()

        class FakeSandbox:
            @staticmethod
            async def get(_name):
                return ExistingSandbox()

            @staticmethod
            async def start(_name, detached):
                self.assertTrue(detached)
                return handle

            @staticmethod
            async def create(*_args, **_kwargs):
                raise AssertionError("existing sandbox must not be recreated")

        microsandbox = types.ModuleType("microsandbox")
        microsandbox.Image = None
        microsandbox.Sandbox = FakeSandbox
        errors = types.ModuleType("microsandbox.errors")
        errors.SandboxNotFoundError = type("SandboxNotFoundError", (Exception,), {})
        errors.SandboxStillRunningError = type("SandboxStillRunningError", (Exception,), {})
        terminal = MicrosandboxTerminal.__new__(MicrosandboxTerminal)
        terminal.session_id = "stopped-resource-test"
        terminal._run = lambda factory: asyncio.run(factory())

        with patch.dict(sys.modules, {"microsandbox": microsandbox, "microsandbox.errors": errors}):
            terminal._connect_or_create()

        self.assertIs(terminal._sandbox, handle)
        self.assertEqual(calls, [WORKSPACE_INIT_COMMAND])

    def test_compose_profiles_define_expected_defaults(self):
        repository = Path(__file__).resolve().parents[1]
        base = (repository / "docker-compose.yml").read_text()
        deployment_config = (repository / "deployment" / "config.yaml").read_text()

        for setting in (
            'SANDBOX_CPUS: "${SANDBOX_CPUS:-1}"',
            'SANDBOX_MEMORY_MB: "${SANDBOX_MEMORY_MB:-1024}"',
            'SANDBOX_DISK_MB: "${SANDBOX_DISK_MB:-4096}"',
        ):
            self.assertIn(setting, base)
        for setting in ('SANDBOX_CPUS: "2"', 'SANDBOX_MEMORY_MB: "4096"'):
            self.assertIn(setting, deployment_config)

        for profile, disk_mib in (
            ("dev", 4096),
            ("next-dev", 12288),
            ("staging", 10240),
            ("prod", 25600),
        ):
            with self.subTest(profile=profile):
                exports = subprocess.check_output(
                    [sys.executable, repository / "deployment/load_env.py", profile],
                    text=True,
                )
                self.assertIn(f'export SANDBOX_DISK_MB="{disk_mib}"', exports.splitlines())


if __name__ == "__main__":
    unittest.main()
