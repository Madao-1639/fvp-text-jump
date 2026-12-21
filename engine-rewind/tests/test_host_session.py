"""Exercise the launcher protocol with synthetic data and no game window."""
from multiprocessing.connection import Client
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"plugin-host"), str(ROOT), str(ROOT/"hoshimemo-engine-rewind")]
import host_manager as manager
import host_session as session

HD = manager.engine.PROFILES["hoshimemo-hd"]
FHD = manager.engine.PROFILES["astralair-fhd"]


class HostSession(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.game = Path(tmp.name).resolve()/"测试-XX"
        self.game.mkdir()
        (self.game/".rwbench").mkdir()

    def test_snapshot_round_trip_and_automatic_stop(self):
        game = self.game
        cache = game/"FVPLOG.ini"
        cache.write_bytes(b"original loader cache")
        result = []
        workers = []

        def start(mode, pipe, layout, plugin_session):
            token, plan = plugin_session
            self.assertEqual(plan, "Text-Jump:"+"a"*64)
            self.assertEqual(mode, "chunks")
            cache.write_bytes(manager.engine.launch_lab.launcher_cache(game/HD.executable))

            def simulate():
                with Client(r"\\.\pipe\fvp-host-"+token, family="AF_PIPE") as lifetime:
                    lifetime.send_bytes(b"Text-Jump ready")
                    lifetime.send_bytes(b"host ready")
                    with Client(pipe, family="AF_PIPE") as c:
                        c.send_bytes(b"W 1")
                        c.send_bytes(b"synthetic snapshot")
                        result.append(struct.unpack("<I", c.recv_bytes())[0])
                    with Client(pipe, family="AF_PIPE") as c:
                        c.send_bytes(b"R 1")
                        result.append(struct.unpack("<I", c.recv_bytes())[0])
                        result.append(c.recv_bytes())
            workers.append(threading.Thread(target=simulate))
            workers[0].start()
            return Mock()

        session.run(game, HD, [{"id":"Text-Jump", "sha256":"a"*64}], object(), start=start, timeout=4)
        workers[0].join(2)
        self.assertEqual(result, [1, len(b"synthetic snapshot"), b"synthetic snapshot"])
        self.assertEqual(cache.read_bytes(), b"original loader cache")

    def test_no_plugin_no_database_and_no_alias_left(self):
        seen = []

        def start(mode, pipe, layout, plugin_session):
            token, plan = plugin_session
            self.assertFalse(pipe or layout or plan)
            seen.append(manager.engine.launch_lab.GAME)
            self.assertEqual(seen[0].resolve(), self.game)
            with Client(r"\\.\pipe\fvp-host-"+token, family="AF_PIPE") as c:
                c.send_bytes(b"host ready")
            return Mock()

        session.run(self.game, FHD, [], None, start=start, timeout=4)
        self.assertFalse(seen[0].exists())
        self.assertTrue(self.game.exists())
        self.assertFalse((self.game/".rwbench/history.sqlite3").exists())

    def test_discard_bad_plugin_and_rollback(self):
        key = "hoshimemo-hd"
        state = self.game/manager.STATE
        (state/"plugins").mkdir(parents=True)
        dll = manager.module_path(state, "Example")
        dll.write_bytes(b"old")
        meta = dict(id="Example", games=[key], version="1", interface="FvpPlugin", arch="x86",
                    abi_version=1, sha256=manager.player.sha(b"old"))
        registry = manager.encode({"Example":dict(enabled=True, manifest=meta)})
        (state/"plugins.json").write_bytes(registry)
        original = manager.player.atomic

        def fail_record(path, contents):
            if path.name == "plugins.json":
                raise OSError("simulated disk full")
            original(path, contents)

        with patch.object(manager, "package", return_value=(meta, b"new")), \
                patch.object(manager.player, "atomic", side_effect=fail_record):
            with self.assertRaises(OSError):
                manager.manage(self.game, key, HD, "add", "dummy")
        self.assertEqual(dll.read_bytes(), b"old")
        self.assertEqual((state/"plugins.json").read_bytes(), registry)
        dll.write_bytes(b"unexpected")
        with patch.object(manager.engine, "require_components"):
            self.assertEqual(manager.plan(self.game, key, HD), ([], None))
            with self.assertRaises(ValueError):
                manager.plan(self.game, key, HD, strict=True)


if __name__ == "__main__":
    unittest.main()
