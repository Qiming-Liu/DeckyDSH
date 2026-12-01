import json
import queue
import shutil
import subprocess
import threading
import unittest
from pathlib import Path

import asr
import paths
import voice
from tests.backend.test_install import Response
from tests.backend.test_voice import FakeProcess, make_archive, pin


class FakeWorker:
    """Stands in for asr_worker.py: answers each request line with the next scripted reply."""

    def __init__(self, replies, first='{"ready": true}'):
        self.requests = []
        self._out: queue.Queue = queue.Queue()
        if first is not None:
            self._out.put(first + "\n")
        self._replies = list(replies)
        self.returncode = None
        self.stdin = self
        self.stdout = iter(self._out.get, None)

    # stdin
    def write(self, text):
        request = json.loads(text)
        self.requests.append(request)
        if request["op"] in ("preview", "finish") and self._replies:
            self._out.put(json.dumps(self._replies.pop(0)) + "\n")

    def flush(self):
        pass

    def close(self):
        self.returncode = 0
        self._out.put(None)

    # process
    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.close()


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.lib = Path(paths.VOICE_DIR) / "engine-9" / "lib"
        shutil.rmtree(paths.VOICE_DIR, ignore_errors=True)
        self.lib.mkdir(parents=True)
        (self.lib / asr.LIBRARY).write_bytes(b"")
        self.config = {"engine": "9", "lib_dir": str(self.lib), "language": "auto"}
        self.spawned = []

    def worker(self, *fakes, python="/usr/bin/python3"):
        fakes = list(fakes)

        def popen(argv, **kwargs):
            self.spawned.append(argv)
            return fakes.pop(0)
        return asr.Worker(popen, lambda name, path: python, idle=60, load_timeout=1, reply_timeout=1)

    def test_one_loaded_worker_serves_previews_and_the_result(self):
        fake = FakeWorker([{"segments": ["你好"], "partial": "世"}, {"segments": ["你好", "世界"]}])
        worker = self.worker(fake)
        self.assertTrue(worker.begin(self.config, Path("/tmp/a.wav")))
        self.assertEqual(worker.preview(), {"segments": ["你好"], "partial": "世"})
        self.assertEqual(worker.finish(), {"segments": ["你好", "世界"]})
        self.assertEqual([request["op"] for request in fake.requests], ["begin", "preview", "finish"])
        # The next recording reuses the same process: the model is not loaded again.
        self.assertTrue(worker.begin(self.config, Path("/tmp/b.wav")))
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.spawned[0][1:3], ["-I", str(asr.WORKER)])
        worker.close()

    def test_without_the_c_library_or_python_it_steps_aside(self):
        (self.lib / asr.LIBRARY).unlink()
        self.assertFalse(self.worker().begin(self.config, Path("/tmp/a.wav")))
        (self.lib / asr.LIBRARY).write_bytes(b"")
        self.assertFalse(self.worker(python=None).begin(self.config, Path("/tmp/a.wav")))
        self.assertEqual(self.spawned, [])

    def test_a_library_added_later_is_used_by_the_next_recording(self):
        (self.lib / asr.LIBRARY).unlink()
        worker = self.worker(FakeWorker([]))
        self.assertFalse(worker.begin(self.config, Path("/tmp/a.wav")))
        (self.lib / asr.LIBRARY).write_bytes(b"")
        self.assertTrue(worker.begin(self.config, Path("/tmp/b.wav")))
        worker.close()

    def test_a_worker_that_fails_to_load_is_not_started_again(self):
        worker = self.worker(FakeWorker([], first='{"error": "OSError: no model"}'))
        self.assertTrue(worker.begin(self.config, Path("/tmp/a.wav")))
        self.assertIsNone(worker.preview())
        self.assertFalse(worker.begin(self.config, Path("/tmp/b.wav")))
        self.assertEqual(len(self.spawned), 1)

    def test_a_silent_worker_is_given_up(self):
        fake = FakeWorker([])  # never answers the preview
        worker = self.worker(fake)
        worker.begin(self.config, Path("/tmp/a.wav"))
        self.assertIsNone(worker.preview())
        self.assertEqual(fake.returncode, 0)  # stopped
        self.assertIsNone(worker.finish())

    def test_it_stops_once_idle(self):
        fake = FakeWorker([{"segments": []}])
        worker = asr.Worker(lambda argv, **kwargs: fake, lambda name, path: "/usr/bin/python3", idle=0.01,
                            load_timeout=1, reply_timeout=1)
        worker.begin(self.config, Path("/tmp/a.wav"))
        worker.finish()
        stopped = threading.Event()
        for _ in range(200):
            if fake.returncode is not None:
                stopped.set()
                break
            threading.Event().wait(0.01)
        self.assertTrue(stopped.is_set())


class FakeSpeech:
    def __init__(self, preview=None, finish=None):
        self.calls = []
        self._preview, self._finish = preview, finish

    def begin(self, config, wav):
        self.calls.append(("begin", config["language"]))
        return self._preview is not None

    def preview(self):
        self.calls.append(("preview",))
        return self._preview

    def finish(self):
        self.calls.append(("finish",))
        return self._finish

    def abandon(self):
        self.calls.append(("abandon",))


class RecorderSpeechTest(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(paths.VOICE_DIR, ignore_errors=True)
        self.manifest = {"engine": "9", "binary": "recognize", "assets": {"linux-x64": pin("e", b"e")},
                         "models": {"model": pin("m", b"m"), "tokens": pin("t", b"t"), "vad": pin("v", b"v")}}
        paths.VOICE_DIR.mkdir(parents=True)
        (paths.VOICE_DIR / voice.MARKER).write_text(
            '{"fingerprint": "%s"}' % voice.fingerprint(self.manifest, "linux-x64"), encoding="utf-8")
        self.commands = []

    def recorder(self, speech):
        def popen(argv, **kwargs):
            self.commands.append(argv)
            return FakeProcess(Path(argv[-1]))

        def run(argv, **kwargs):
            self.commands.append(argv)
            return subprocess.CompletedProcess(argv, 0, "0.1 -- 0.9: 命令行\n", "")
        recorder = voice.Recorder(self.manifest, popen, run, lambda name, path: f"/usr/bin/{name}", "linux-x64")
        recorder.speech = speech
        return recorder

    def test_previews_and_the_result_come_from_the_loaded_worker(self):
        speech = FakeSpeech({"segments": ["hello"], "partial": "world"}, {"segments": ["hello", "world"]})
        recorder = self.recorder(speech)
        recorder.start("en")
        self.assertEqual(recorder.preview(), "hello world")
        self.assertEqual(recorder.stop(), "hello world")
        self.assertEqual(speech.calls[0], ("begin", "en"))
        # Only the recorder ran: no command-line recognizer.
        self.assertEqual(len(self.commands), 1)

    def test_without_the_worker_the_command_line_recognizes(self):
        speech = FakeSpeech()
        recorder = self.recorder(speech)
        recorder.start()
        self.assertEqual(recorder.stop(), "命令行")
        self.assertEqual(Path(self.commands[1][0]).name, "recognize")
        self.assertIn(("abandon",), speech.calls)

    def test_the_worker_loads_what_the_command_line_uses(self):
        config = voice.worker_config(self.manifest, "zh")
        self.assertEqual(Path(config["lib_dir"]).parts[-2:], ("engine-9", "lib"))
        self.assertEqual((Path(config["model"]).name, Path(config["vad"]).name, config["language"]), ("m", "v", "zh"))
        self.assertEqual(voice.worker_config(self.manifest, "klingon")["language"], "auto")


class LibraryUpgradeTest(unittest.TestCase):
    """Installs made before the speech worker get its C library from the engine archive alone."""

    def setUp(self):
        shutil.rmtree(paths.VOICE_DIR, ignore_errors=True)
        self.archive = make_archive(("bin/recognize", "lib/libonnxruntime.so", f"lib/{asr.LIBRARY}"))
        self.manifest = {"engine": "9", "binary": "recognize", "assets": {"linux-x64": pin("engine.tar.bz2", self.archive)},
                         "models": {"model": pin("m", b"m"), "tokens": pin("t", b"t"), "vad": pin("v", b"v")}}
        paths.VOICE_DIR.mkdir(parents=True)
        (paths.VOICE_DIR / voice.MARKER).write_text(
            '{"fingerprint": "%s"}' % voice.fingerprint(self.manifest, "linux-x64"), encoding="utf-8")
        voice.binary(self.manifest).parent.mkdir(parents=True)
        voice.binary(self.manifest).write_bytes(b"old program")
        self.requests = []

    def opener(self, request, timeout):
        self.requests.append(request.full_url)
        return Response(self.archive)

    def test_only_the_engine_archive_is_fetched_and_only_the_library_changes(self):
        self.assertTrue(voice.add_worker_library(self.manifest, "linux-x64", self.opener))
        library = voice.engine_dir(self.manifest) / "lib" / asr.LIBRARY
        self.assertEqual(library.read_bytes(), f"lib/{asr.LIBRARY}".encode())
        self.assertEqual(voice.binary(self.manifest).read_bytes(), b"old program")
        self.assertEqual(self.requests, ["https://example.test/engine.tar.bz2"])
        self.assertTrue(voice.is_installed(self.manifest, "linux-x64"))
        self.assertFalse((paths.VOICE_DIR / ".library-download").exists())
        # Already there: nothing is fetched again.
        self.assertTrue(voice.add_worker_library(self.manifest, "linux-x64", self.opener))
        self.assertEqual(len(self.requests), 1)

    def test_a_damaged_archive_adds_nothing(self):
        self.archive = self.archive[:-1] + b"x"
        self.assertFalse(voice.add_worker_library(self.manifest, "linux-x64", self.opener))
        self.assertFalse((voice.engine_dir(self.manifest) / "lib" / asr.LIBRARY).exists())

    def test_nothing_is_fetched_without_an_installed_engine(self):
        voice.binary(self.manifest).unlink()
        self.assertFalse(voice.add_worker_library(self.manifest, "linux-x64", self.opener))
        self.assertEqual(self.requests, [])


if __name__ == "__main__":
    unittest.main()
