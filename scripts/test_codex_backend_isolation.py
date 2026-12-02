#!/usr/bin/env python3
"""Regression tests for strict Codex runner backend isolation."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import run_task_evolver_parallel_codex as runtime


class BackendIsolationTests(unittest.TestCase):
    def args(self, backend: str, **overrides) -> SimpleNamespace:
        values = {
            "backend": backend,
            "codex_bin": "codex",
            "codex_home": None,
            "model": "gpt-5.5",
            "proxy": None,
            "no_ephemeral": False,
            "no_bypass": True,
            "reasoning_effort": None,
            "api_key": None,
            "api_key_file": None,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_openai_api_receives_only_its_api_credential(self) -> None:
        inherited = {
            "CODEX_API_KEY": "must-not-leak",
            "CODEX_ACCESS_TOKEN": "must-not-leak",
            "MR_KEY": "must-not-leak",
            "OPENAI_API_KEY": "openai-api-only",
        }
        with patch.dict(os.environ, inherited, clear=True):
            cmd, env, model = runtime.prepare_codex_invocation(
                self.args(runtime.BACKEND_OPENAI_API),
                "prompt",
                Path("/tmp/last.txt"),
            )

        self.assertEqual("gpt-5.5", model)
        self.assertEqual("openai-api-only", env["OPENAI_API_KEY"])
        for key in ("CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "MR_KEY"):
            self.assertNotIn(key, env)
        self.assertIn("--ignore-user-config", cmd)
        self.assertIn("model_provider=cua_see_api", cmd)
        self.assertNotIn("model_provider=openai", cmd)
        self.assertFalse(any("forced_login_method" in item for item in cmd))

    def test_subscription_receives_no_provider_api_credentials(self) -> None:
        inherited = {key: "must-not-leak" for key in runtime._PROVIDER_ENV_VARS}
        args = self.args(
            runtime.BACKEND_CODEX_SUBSCRIPTION,
            codex_home="/tmp/codex-subscription-home",
        )
        with patch.dict(os.environ, inherited, clear=True):
            cmd, env, model = runtime.prepare_codex_invocation(
                args, "prompt", Path("/tmp/last.txt")
            )

        self.assertEqual("gpt-5.5", model)
        self.assertEqual(
            str(Path("/tmp/codex-subscription-home").resolve()),
            env["CODEX_HOME"],
        )
        for key in runtime._PROVIDER_ENV_VARS:
            self.assertNotIn(key, env)
        self.assertIn("--ignore-user-config", cmd)
        self.assertIn("model_provider=openai", cmd)
        self.assertFalse(any("model_provider=cua_see_api" in item for item in cmd))
        self.assertIn('forced_login_method="chatgpt"', cmd)

    def test_subscription_rejects_api_key(self) -> None:
        args = self.args(
            runtime.BACKEND_CODEX_SUBSCRIPTION,
            api_key="mixed-credential",
        )
        with self.assertRaisesRegex(ValueError, "cannot be used"):
            runtime.validate_backend_args(args)

    def test_openai_api_rejects_codex_home(self) -> None:
        args = self.args(runtime.BACKEND_OPENAI_API, codex_home="/srv/codex-home")
        with self.assertRaisesRegex(ValueError, "cannot be used"):
            runtime.validate_backend_args(args)

    def test_subscription_rejects_provider_prefixed_model(self) -> None:
        args = self.args(
            runtime.BACKEND_CODEX_SUBSCRIPTION,
            model="vendor/gpt-5.5",
        )
        with self.assertRaisesRegex(ValueError, "without a provider prefix"):
            runtime.validate_backend_args(args)

    def test_subscription_preflight_rejects_api_key_login(self) -> None:
        args = self.args(runtime.BACKEND_CODEX_SUBSCRIPTION)
        status = SimpleNamespace(
            returncode=0,
            stdout="Logged in using an API key\n",
            stderr="",
        )
        with patch.object(runtime.subprocess, "run", return_value=status):
            with self.assertRaisesRegex(RuntimeError, "not with ChatGPT"):
                runtime.preflight_backend(args)

    def test_subscription_preflight_scrubs_api_env(self) -> None:
        args = self.args(runtime.BACKEND_CODEX_SUBSCRIPTION)
        status = SimpleNamespace(
            returncode=0,
            stdout="Logged in using ChatGPT\n",
            stderr="",
        )
        inherited = {
            "CODEX_API_KEY": "must-not-leak",
            "CODEX_ACCESS_TOKEN": "must-not-leak",
        }
        with patch.dict(os.environ, inherited, clear=True):
            with patch.object(
                runtime.subprocess, "run", return_value=status
            ) as run:
                result = runtime.preflight_backend(args)

        self.assertEqual("Logged in using ChatGPT", result)
        child_env = run.call_args.kwargs["env"]
        for key in inherited:
            self.assertNotIn(key, child_env)


if __name__ == "__main__":
    unittest.main()
