import hashlib
import io
import json
import shutil
import tempfile
import unittest
import unittest.mock
import urllib.error
import zipfile
from pathlib import Path

import api_key
import installer
import paths
import runtime
import plugin_settings as settings
import providers

PREFIX = runtime.WHEEL_RUNTIME_PREFIX
EXE = runtime.executable_name("linux-x64")


def make_wheel(extra=()):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data, mode in [(PREFIX + EXE, b"#!/bin/sh\n", 0o755), (PREFIX + EXE + "-rg", b"rg", 0o755),
                                 (PREFIX + "linux-x64/downloads.json", b"{}", 0o644), *extra]:
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o100000 | mode) << 16
            archive.writestr(info, data)
        archive.writestr("deepseek_harness_runtime/__init__.py", "")
    return buffer.getvalue()


class Response(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class InstallTest(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(paths.DATA_DIR, ignore_errors=True)
        self.wheel = make_wheel()
        self.requests = []

    def manifest(self, wheel=None):
        wheel = wheel or self.wheel
        return {"dsh": "0.2.2-rc.2", "glibc": "2.28", "assets": {"linux-x64": {
            "file": "runtime.whl", "urls": ["https://example.test/runtime.whl"], "size": len(wheel),
            "sha256": hashlib.sha256(wheel).hexdigest()}}}

    def opener(self, served=None):
        served = served if served is not None else self.wheel

        def open_url(request, timeout):
            self.requests.append(request.get_header("Range"))
            start = int(request.get_header("Range")[6:-1]) if request.get_header("Range") else 0
            return Response(served[start:], 206 if start else 200)
        return open_url

    def install(self, manifest=None, opener=None):
        job = installer.Installer(manifest or self.manifest(), "linux-x64", opener or self.opener(),
                                  smoke=lambda exe: "dsh 0.2.2-rc.2" if exe.is_file() else "")
        job.run()
        return job.snapshot()

    def test_install_unpacks_runtime_and_marks_it_last(self):
        self.assertEqual(self.install()["phase"], "done")
        root = paths.runtime_dir("0.2.2-rc.2")
        self.assertTrue((root / EXE).is_file() and (root / "linux-x64" / "downloads.json").is_file())
        self.assertTrue(runtime.is_installed("0.2.2-rc.2", self.manifest()["assets"]["linux-x64"]["sha256"]))
        self.assertFalse(any(paths.DOWNLOAD_DIR.iterdir()))
        self.assertFalse(paths.STAGING_DIR.exists())

    def test_damaged_download_is_deleted_and_nothing_installed(self):
        state = self.install(opener=self.opener(b"x" * len(self.wheel)))
        self.assertEqual((state["phase"], state["error"]), ("error", "checksum"))
        self.assertFalse(any(paths.DOWNLOAD_DIR.iterdir()))
        self.assertIsNone(runtime.read_marker("0.2.2-rc.2"))

    def test_partial_download_continues_with_a_range_request(self):
        paths.DOWNLOAD_DIR.mkdir(parents=True)
        (paths.DOWNLOAD_DIR / "runtime.whl.part").write_bytes(self.wheel[:100])
        self.assertEqual(self.install()["phase"], "done")
        self.assertEqual(self.requests, ["bytes=100-"])

    def test_unreachable_source_falls_back_to_the_next_mirror(self):
        manifest = self.manifest()
        manifest["assets"]["linux-x64"]["urls"] = ["https://blocked.test/runtime.whl", "https://mirror.test/runtime.whl"]
        served = self.opener()
        tried = []

        def open_url(request, timeout):
            tried.append(request.full_url)
            if request.full_url.startswith("https://blocked.test/"):
                raise urllib.error.URLError("unreachable")
            return served(request, timeout)
        self.assertEqual(self.install(manifest, open_url)["phase"], "done")
        self.assertEqual(tried, manifest["assets"]["linux-x64"]["urls"])

    def test_network_failure_is_reported(self):
        def fail(request, timeout):
            raise urllib.error.URLError("offline")
        self.assertEqual(self.install(opener=fail)["error"], "network")

    def test_wheel_paths_outside_the_runtime_folder_are_refused(self):
        wheel = make_wheel([(PREFIX + "../escape", b"x", 0o644)])
        state = self.install(self.manifest(wheel), self.opener(wheel))
        self.assertEqual(state["error"], "extract")
        self.assertFalse((paths.RUNTIME_DIR / "escape").exists())

    def test_runtime_that_fails_to_start_is_not_installed(self):
        def broken(exe):
            raise installer.InstallError("smoke")
        job = installer.Installer(self.manifest(), "linux-x64", self.opener(), smoke=broken)
        job.run()
        self.assertEqual(job.snapshot()["error"], "smoke")
        self.assertIsNone(runtime.read_marker("0.2.2-rc.2"))


class ApiKeyTest(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(paths.DSH_HOME, ignore_errors=True)

    def test_save_replaces_only_its_own_line(self):
        paths.DSH_HOME.mkdir(parents=True)
        api_key.env_file().write_text("OTHER=1\nDEEPSEEK_API_KEY=old\n", encoding="utf-8")
        api_key.save(" sk-new ")
        self.assertEqual(api_key.env_file().read_text(encoding="utf-8"), "OTHER=1\nDEEPSEEK_API_KEY=sk-new\n")
        self.assertTrue(api_key.has_key())

    def test_keys_that_could_break_the_env_file_are_refused(self):
        for bad in ("", "sk-a b", "sk-a\nX=1", 'sk-"x"'):
            with self.assertRaises(ValueError):
                api_key.save(bad)
        self.assertFalse(api_key.has_key())

    def test_check_reports_rejected_keys(self):
        def refuse(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)
        self.assertEqual(api_key.check("sk-x", opener=refuse), "invalid")
        self.assertEqual(api_key.check("sk-x", opener=lambda r, timeout: Response(json.dumps({"data": []}).encode())), "ok")

    def test_each_provider_keeps_its_own_key_line(self):
        api_key.save("sk-deep")
        api_key.save("sk-open", "openai")
        self.assertEqual(api_key.read(), "sk-deep")
        self.assertEqual(api_key.read("openai"), "sk-open")
        self.assertEqual(api_key.keyed(), ["deepseek", "openai"])
        self.assertEqual(api_key.environment(), {"DEEPSEEK_API_KEY": "sk-deep", "OPENAI_API_KEY": "sk-open"})
        self.assertFalse(api_key.has_key("anthropic"))

    def test_providers_are_asked_with_their_own_auth(self):
        seen = []

        def answer(request, timeout):
            seen.append((request.full_url, dict(request.header_items())))
            if "googleapis" in request.full_url:
                return Response(json.dumps({"models": [
                    {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]}]}).encode())
            return Response(json.dumps({"data": [{"id": "claude-sonnet-4-5"}, {"id": "gpt-5"}, {"id": "text-embedding-3-small"}]}).encode())

        self.assertEqual(api_key.probe("k1", "anthropic", answer),
                         ("ok", [{"id": "gpt-5", "vision": True}, {"id": "claude-sonnet-4-5", "vision": True}]))
        self.assertEqual(seen[-1][1]["X-api-key"], "k1")
        self.assertEqual(api_key.probe("k2", "google", answer), ("ok", [{"id": "gemini-2.5-flash", "vision": True}]))
        self.assertEqual(seen[-1][1]["X-goog-api-key"], "k2")
        api_key.probe("k3", "openrouter", answer)
        self.assertTrue(seen[-2][0].endswith("/api/v1/key"))
        self.assertEqual(seen[-1][1]["Authorization"], "Bearer k3")

    def test_listings_say_which_models_see_screenshots(self):
        router = {"data": [{"id": "deepseek/deepseek-v4", "architecture": {"input_modalities": ["text"]}},
                           {"id": "google/gemini-2.5-flash", "architecture": {"input_modalities": ["text", "image"]}}]}
        self.assertEqual(providers.chat_models("openrouter", router),
                         [{"id": "google/gemini-2.5-flash", "vision": True}, {"id": "deepseek/deepseek-v4", "vision": False}])
        grok = {"models": [{"id": "grok-4", "input_modalities": ["text", "image"]}, {"id": "grok-3-mini", "input_modalities": ["text"]}]}
        self.assertEqual([m["vision"] for m in providers.chat_models("xai", grok)], [True, False])
        mistral = {"data": [{"id": "mistral-medium-latest", "capabilities": {"vision": True}}, {"id": "codestral-latest", "capabilities": {}}]}
        self.assertEqual([m["vision"] for m in providers.chat_models("mistral", mistral)], [True, False])
        openai = {"data": [{"id": "gpt-5"}, {"id": "o3-mini"}, {"id": "gpt-3.5-turbo"}]}
        self.assertEqual([(m["id"], m["vision"]) for m in providers.chat_models("openai", openai)],
                         [("o3-mini", False), ("gpt-5", True), ("gpt-3.5-turbo", False)])
        # A provider starts on a model that reads screenshots when it has one.
        self.assertEqual(providers.default_model("openrouter", providers.chat_models("openrouter", router)), "google/gemini-2.5-flash")
        self.assertEqual(providers.default_model("xai", [{"id": "grok-4", "vision": False}, {"id": "grok-2-vision", "vision": True}]),
                         "grok-2-vision")

    def test_using_a_new_providers_key_switches_new_chats_to_it(self):
        settings_file = paths.SETTINGS_FILE
        settings_file.unlink(missing_ok=True)
        self.addCleanup(lambda: settings_file.unlink(missing_ok=True))
        listing = {"data": [{"id": "gpt-4o"}, {"id": "gpt-5"}, {"id": "gpt-5-2025-08-07"}, {"id": "whisper-1"}]}
        result = api_key.use("sk-open", "openai", lambda r, timeout: Response(json.dumps(listing).encode()))
        self.assertEqual(result, "ok")
        values = settings.load()
        self.assertEqual((values["provider"], values["model"]), ("openai", "gpt-5"))
        self.assertEqual([m["id"] for m in providers.load_models()["openai"]], ["gpt-5-2025-08-07", "gpt-5", "gpt-4o"])
        empty = api_key.use("sk-x", "xai", lambda r, timeout: Response(json.dumps({"models": []}).encode()))
        self.assertEqual(empty, "no_models")
        self.assertFalse(api_key.has_key("xai"))


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "settings.json"
        self.workspace = str(Path(tempfile.mkdtemp()) / "workspace")

    def test_full_access_needs_the_risk_confirmation(self):
        with self.assertRaises(ValueError):
            settings.save({"default_permission": "danger-full-access", "workspace": self.workspace}, self.path)
        saved = settings.save({"default_permission": "danger-full-access", "risk_accepted": True,
                               "workspace": self.workspace}, self.path)
        self.assertEqual(settings.load(self.path)["default_permission"], saved["default_permission"])
        self.assertTrue(Path(self.workspace).is_dir())

    def test_the_old_default_workspace_moves_to_the_new_one(self):
        self.path.write_text(json.dumps({"workspace": str(paths.OLD_DEFAULT_WORKSPACE), "upload_session_log": True}),
                             encoding="utf-8")
        self.assertEqual(settings.load(self.path)["workspace"], str(paths.DEFAULT_WORKSPACE))
        self.assertTrue(settings.load(self.path)["live_voice_text"])
        self.assertNotIn("upload_session_log", settings.load(self.path))


if __name__ == "__main__":
    unittest.main()


class DshEnvironmentTest(unittest.TestCase):
    def test_dsh_gets_the_user_session_runtime_folder(self):
        runtime_dir = Path(tempfile.mkdtemp())
        (runtime_dir / "bus").touch()
        real_path = installer.Path

        def fake_path(value, *rest):
            return runtime_dir if str(value) == "/run/user/1000" else real_path(value, *rest)
        with unittest.mock.patch.object(installer.os, "getuid", create=True, return_value=1000), \
                unittest.mock.patch.object(installer, "Path", side_effect=fake_path):
            env = installer.dsh_environment()
        self.assertEqual(env["XDG_RUNTIME_DIR"], str(runtime_dir))
        self.assertEqual(env["DBUS_SESSION_BUS_ADDRESS"], f"unix:path={runtime_dir / 'bus'}")
