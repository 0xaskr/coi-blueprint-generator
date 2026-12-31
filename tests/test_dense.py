from contextlib import redirect_stderr
from copy import deepcopy
from dataclasses import replace
from io import StringIO
from math import inf
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from coi_blueprint import dense
from coi_blueprint.blueprint import Entity, Port
from coi_blueprint.compact import _route
from coi_blueprint.native import Link, Network
from coi_blueprint.prototypes import validate_snapshot
from tests.test_native_layout import native_request
from tools import build_dense, build_windows


def chains(count=2):
    variants, links = {}, []
    for lane in range(count):
        for index in range(4):
            key = f"{lane}-{index}"
            ports = []
            if index:
                ports.append(Port("in", direction=3))
                links.append(Link(f"{lane}-{index-1}", key, int(index > 1), 0, "x", 1, "belt", 60, True))
            if index != 3:
                ports.append(Port("out", direction=1))
            variants[key] = [
                Entity(key, "machine", recipe=str(index), rotation=r,
                       ports=[replace(p, direction=(p.direction+r) % 4) for p in ports])
                for r in range(4)
            ]
    return Network(variants, links, [])


class DenseTests(unittest.TestCase):
    def test_missing_program_is_reported_only_for_eligible_groups(self):
        with TemporaryDirectory() as tmp, patch.object(dense, "BINARY", Path(tmp) / "dense_tree"), \
                patch.object(subprocess, "run") as run:
            baseline = object()
            for graph, budget, eligible in [(chains(), 2999, False), (chains(0), 3000, False),
                                           (chains(1), 3000, True), (chains(), 3000, True)]:
                stats = {}
                self.assertIs(dense.improve(graph, inf, inf, baseline, budget, stats), baseline)
                self.assertEqual("dense_diagnostic" in stats, eligible)
                if eligible:
                    self.assertIn("tools/build_dense.py", stats["dense_diagnostic"])
            run.assert_not_called()

    def test_no_unverified_reflections(self):
        snapshot = native_request()["rules"]["prototype_snapshot"]
        source = snapshot["machines"]["source"]
        source["rotations"] = [dict(deepcopy(source["rotations"][0]), rot=i) for i in range(4)]
        source["reflections"] = deepcopy(source["rotations"])
        validate_snapshot(snapshot)
        source["reflections"][0]["ports"][0]["name"] = "invalid"
        with self.assertRaisesRegex(ValueError, "reflections.ports"):
            validate_snapshot(snapshot)
        source["reflections"].pop()
        with self.assertRaisesRegex(ValueError, "reflections"):
            validate_snapshot(snapshot)

    def test_single_tree_is_searched_but_disconnected_cycle_is_rejected(self):
        forest = chains(1)
        stats = {"feasible": 0}
        with patch.object(dense, "BINARY", Path(__file__)), patch.object(dense, "_parallel", return_value=[]) as run:
            dense.improve(forest, inf, inf, None, 3000, stats)
            run.assert_called_once()
            run.reset_mock()
            forest.links[-1] = replace(forest.links[-1], target="0-0")
            dense.improve(forest, inf, inf, None, 3000, stats)
            run.assert_not_called()

    def test_invalid_occupancy_not_trusted(self):
        group = chains(1)
        row = [1, 1, 0] + [v for i in range(4) for v in (i, 0, 0, 0)]
        self.assertIsNone(dense.materialize(group, row))

    def test_failure_keeps_previous_solution(self):
        network = chains()
        baseline = object()
        stats = {}
        with patch.object(dense, "BINARY", Path(__file__)), \
                patch.object(dense, "_parallel", side_effect=OSError("unavailable")):
            result = dense.improve(network, inf, inf, baseline, 3000, stats)
        self.assertIs(result, baseline)
        self.assertIn("unavailable", stats["dense_diagnostic"])

    @unittest.skipUnless(dense.BINARY.is_file(), "需要先编译可选的 C++ 搜索器")
    def test_parallel_search_reproducible_and_respects_rectangle(self):
        results = []
        for workers in (1, 2):
            stats = dict(feasible=0)
            network = chains()
            with patch.dict(os.environ, COI_DENSE_WORKERS=str(workers)):
                best = dense.improve(network, 4, 2, None, 3000, stats)
            self.assertEqual(stats["dense_workers"], workers)
            self.assertGreater(stats["dense_joins"], 0)
            self.assertGreater(stats["dense_moves"], 0)
            self.assertEqual(best.score[:2], (8, 2))
            self.assertEqual(best, _route(best.machines, network.links, 4, 2))
            results.append(best)
        self.assertEqual(*results)

    @unittest.skipUnless(dense.BINARY.is_file(), "需要先编译可选的 C++ 搜索器")
    def test_invalid_child_index_rejected(self):
        group = chains(1)
        with self.assertRaises(subprocess.CalledProcessError):
            dense.search(group, dense.describe(group).replace("0 1 0 0 1\n", "0 4 0 0 1\n"),
                         dense.BINARY, 0, 20, 4, 7)


    @unittest.skipUnless(dense.BINARY.is_file(), "需要先编译可选的 C++ 搜索器")
    def test_warm_start_validates_ports_and_routes_a_cycle(self):
        # 四个单格节点的有向环，首选布局正好填满 2×2 框，四条边都可直连。
        rows = ["4 4 2 2 7 1"]
        for i in range(4):
            rows.extend(("0 1", "1 1 2", f"0 0 {(i+1)%4}", f"0 0 {(i+2)%4}"))
        rows.extend(f"{i} {(i+1)%4} 0 1 1 0 0 0" for i in range(4))
        rows.extend(("1", "0 0 0", "1 0 0", "1 1 0", "0 1 0"))
        data = "\n".join(rows)+"\n"
        cmd = [str(dense.BINARY), "--network"]
        result = subprocess.run(cmd, input=data, text=True, capture_output=True, check=True)
        self.assertEqual(result.stdout.splitlines()[0], "1 0 0 0")
        self.assertEqual(result.stdout.splitlines()[-4:], ["0 0 0"]*4)
        for invalid in (data.replace("0 1\n", "-1 1\n", 1), data.replace("0 1 1 0 0 0", "0 2 1 0 0 0")):
            with self.assertRaises(subprocess.CalledProcessError):
                subprocess.run(cmd, input=invalid, text=True, capture_output=True, check=True)


class DenseBuildTests(unittest.TestCase):
    def test_host_and_windows_compilers(self):
        with patch.object(build_dense.shutil, "which", side_effect={"g++": "g++", "zig": "zig"}.get):
            self.assertEqual(build_dense._compiler(False), ["g++"])
            if os.name != "nt":
                command = build_dense._compiler(True)
                self.assertEqual(command[:2], ["zig", "c++"])
                self.assertIn("x86_64-windows-gnu", command)
        with patch.object(build_dense.shutil, "which", return_value=None), \
                patch.object(build_dense, "find_spec", return_value=True):
            self.assertEqual(build_dense._compiler(False), [sys.executable, "-m", "ziglang", "c++"])

    def test_build_replaces_binary_only_after_success(self):
        with TemporaryDirectory() as tmp, patch.object(build_dense, "_compiler", return_value=["compiler"]):
            folder = Path(tmp)
            target = folder / "dense_tree.exe"
            target.write_bytes(b"working")

            def compile_source(command, *, check):
                self.assertTrue(check)
                output = Path(command[-1])
                self.assertNotEqual(output, target)
                output.write_bytes(b"new")

            def fail(command, *, check):
                compile_source(command, check=check)
                raise subprocess.CalledProcessError(1, command)

            with patch.object(subprocess, "run", fail), self.assertRaises(subprocess.CalledProcessError):
                build_dense.build(folder, windows=True)
            self.assertEqual(target.read_bytes(), b"working")
            self.assertEqual(list(folder.iterdir()), [target])
            with patch.object(subprocess, "run", compile_source):
                self.assertEqual(build_dense.build(folder, windows=True), target)
            self.assertEqual(target.read_bytes(), b"new")

    def test_windows_package_prefers_prebuilt_and_reports_missing_toolchain(self):
        with TemporaryDirectory() as tmp, patch.object(build_windows, "ROOT", Path(tmp)):
            program = Path("local-data/bin/dense_tree.exe")
            existing = Path(tmp) / program
            existing.parent.mkdir(parents=True)
            existing.write_bytes(b"prebuilt")
            dest = Path(tmp) / "package"
            with patch.object(build_dense, "build") as compile_program:
                build_windows.install_dense(dest)
                compile_program.assert_not_called()
                self.assertEqual((dest / program).read_bytes(), b"prebuilt")
                existing.unlink()
                build_windows.install_dense(dest)
                compile_program.assert_called_once_with((dest / program).parent, windows=True)
            with patch.object(build_dense.shutil, "which", return_value=None), \
                    patch.object(build_dense, "find_spec", return_value=None), redirect_stderr(StringIO()) as message:
                build_windows.install_dense(Path(tmp) / "no-compiler")
                self.assertIn("仅使用 Python", message.getvalue())
                self.assertIn("--windows", message.getvalue())
