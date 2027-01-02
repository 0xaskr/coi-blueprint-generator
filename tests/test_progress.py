"""用独立拼装的最小记录检查存盘匹配和校验，不含游戏文件。"""

import gzip
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from coi_blueprint import progress


def uint(n):
    out = bytearray()
    while n >= 128 and len(out) < 8:
        out.append(128 | (n & 127))
        n >>= 7
    out.append(n)
    return bytes(out)


def string(value):
    return uint(len(value)) + value


def typename(name):
    return string(b"Mafi.Core." + name + b", Mafi.Core, Version=0.8.9.0, Culture=neutral, PublicKeyToken=null")


IDS = ["ResearchStart", "ResearchWheel", "ResearchMetal", "ResearchEnd"]
GAME = 2**62 + 815


def fixture(tick=401, game=GAME, version=363, *, completed=2, manager=(100, 101), current=102, repeat=False):
    build, label = {363: (640, b"0.8.9"), 345: (633, b"0.8.8d")}[version]
    data = b"sepyTdoM" + typename(b"SaveGame.GameSaveInfo") + uint(build) + uint(80) + uint(7) + string(label)
    data += bytes(3) + uint(1) + string(b"map") + uint(0) + uint(800) + uint(8) + uint(completed*2) + uint(0)
    end = b"PublicKeyToken=null]]"
    data += b"Mafi.Core.Entities.Static.Layout.LayoutEntityAddRequest," + end + bytes(8) + uint(tick*2)
    data += bytes([1, 2]) + string(b"Mafi.Event")
    data += b"Mafi.Collections.Queueue`1[[Mafi.Core.Input.IInputCommand," + end + bytes(12) + uint(game*2)
    data += typename(b"Research.ResearchNode") + uint(4)
    data += b"".join(uint(100+i) + uint(1011) for i in range(4)) + uint(1) + uint(current)
    for i, name in enumerate(IDS):
        data += uint(4400+i) + uint(1000)
        if not i:
            data += typename(b"Research.ResearchNodeProto")
        data += string(name.encode())
    for i, state in enumerate([1, 1, 2, 0]):
        times = int(state == 1 or (i == 3 and repeat))
        data += uint(4400+i) + uint(2*state) + uint(32 if state == 2 else 0) + uint(2*times)
    data += uint(len(manager)) + uint(777) + uint(1011) + uint(4) + b"".join(map(uint, manager))
    compressed = gzip.compress(data)
    return struct.pack("<8sIIQIQ4x", b"evaSiFaM", version, 1, len(compressed), 0, len(data)) + compressed


class ProgressTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.game = dict(gameId=str(GAME), sessionId="123", tick=401, date="1-2-3", isPaused=True)
        self.snapshot = {"research": [
            dict(id=key, parents=[] if i == 0 else [IDS[0]], any_parent=False, initial=i == 0, unlocks=[])
            for i, key in enumerate(IDS)
        ]}
        self.directory = patch.object(progress, "save_directory", return_value=self.root)
        self.directory.start()
        self.addCleanup(self.directory.stop)
        live = patch.object(progress, "_game_info", return_value=self.game)
        self.live = live.start()
        self.addCleanup(live.stop)
        self.addCleanup(progress._other_branch.cache_clear)

    def save(self, world, name, data):
        path = self.root / world / (name + ".save")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_loaded_branch_excludes_other_world_and_future_across_polls(self):
        self.save("Island", "loaded", fixture(version=345))
        self.save("Island", "other", fixture(tick=405))
        self.save("Another", "recent", fixture(game=33))
        self.save("Island", "partial", fixture()[:-2])
        result = progress.read_progress(self.snapshot)
        self.assertEqual(len(result["saves"]), 3)
        self.assertEqual(result["live"], dict(date="1-2-3", tick=401, paused=True))
        self.assertEqual(result["save"]["name"], "loaded")
        self.assertEqual(result["save"]["version"], "0.8.8d")
        self.assertEqual(result["save"]["completed_tech"], IDS[:2])
        self.assertEqual(result["save"]["current"], IDS[2])
        self.assertNotIn("gameId", result["live"])
        self.assertNotIn(str(self.root), str(result))

        self.game["tick"] = 410
        self.assertEqual(progress.read_progress(self.snapshot)["save"]["tick"], 401)
        self.save("Island", "autosave", fixture(tick=403))
        self.assertEqual(progress.read_progress(self.snapshot)["save"]["tick"], 403)
        self.game["sessionId"] = "456"
        self.assertEqual(progress.read_progress(self.snapshot)["save"]["tick"], 405)
        self.game["gameId"] = "33"
        self.assertEqual(progress.read_progress(self.snapshot)["save"]["world"], "Another")

    def test_explicit_read_without_running_game_and_expired_key(self):
        path = self.save("Island", "manual", fixture())
        self.live.side_effect = OSError()
        preview = progress.read_progress(self.snapshot)
        self.assertIn("warning", preview)
        self.assertNotIn("save", preview)
        key = preview["saves"][0]["key"]
        self.assertEqual(progress.read_progress(self.snapshot, key)["save"]["completed_tech"], IDS[:2])
        path.unlink()
        self.assertIn("warning", progress.read_progress(self.snapshot, key))

    def test_workbench_sync_only_reports_current_game_and_retries_offline(self):
        self.save("Island", "normal", fixture())
        self.save("Other", "private", fixture(game=10))
        self.live.side_effect = OSError()
        with patch.object(progress, "_files") as scan:
            offline = progress.read_progress(self.snapshot, current_only=True)
            scan.assert_not_called()
        self.assertIn("warning", offline)
        self.assertNotIn("saves", offline)
        self.live.side_effect = None
        result = progress.read_progress(self.snapshot, current_only=True)
        self.assertEqual(result["save"]["world"], "Island")
        self.assertNotIn("saves", result)
        self.assertNotIn("private", str(result))

    def test_save_completed_during_poll_is_reconsidered_on_next_tick(self):
        path = self.save("Island", "autosave", fixture(tick=402))
        with patch.object(progress, "time_ns", return_value=path.stat().st_mtime_ns-1):
            self.assertNotIn("save", progress.read_progress(self.snapshot, current_only=True))
        self.game["tick"] = 410
        self.assertEqual(progress.read_progress(self.snapshot, current_only=True)["save"]["tick"], 402)

    def test_temporary_file_lock_is_retried_without_metadata_change(self):
        self.save("Island", "saving", fixture())
        with patch.object(progress, "_read", side_effect=PermissionError()):
            self.assertNotIn("save", progress.read_progress(self.snapshot))
        self.assertEqual(progress.read_progress(self.snapshot)["save"]["tick"], 401)

    def test_only_previously_applied_research_counts(self):
        self.save("Island", "manual", fixture(repeat=True, manager=(103, 100, 101)))
        result = progress.read_progress(self.snapshot)["save"]
        self.assertEqual(result["completed"], 2)
        self.assertCountEqual(result["completed_tech"], [IDS[0], IDS[1], IDS[3]])
        self.assertNotIn(result["current"], result["completed_tech"])

    def test_inconsistent_research_never_applied(self):
        for i, fields in enumerate([dict(completed=3), dict(current=103), dict(manager=(101, 102))]):
            with self.subTest(fields=fields):
                path = self.save("Island", str(i), fixture(**fields))
                result = progress.read_progress(self.snapshot)
                self.assertIn("warning", result)
                self.assertNotIn("save", result)
                path.unlink()
        self.snapshot["research"][1]["parents"] = [IDS[2]]
        self.save("Island", "broken", fixture())
        self.assertNotIn("save", progress.read_progress(self.snapshot))

    def test_never_falls_back_to_unrelated_or_invalid_saves(self):
        self.save("Elsewhere", "latest", fixture(game=7))
        self.save("Island", "ahead", fixture(tick=500))
        self.save("Island", "corrupt", b"invalid")
        self.save("Island", "too-large", struct.pack("<8sIIQIQ4x", b"evaSiFaM", 363, 1, 1, 0, 2**40) + b"x")
        result = progress.read_progress(self.snapshot)
        self.assertEqual(len(result["saves"]), 2)
        self.assertNotIn("save", result)
        self.assertIn("warning", result)
