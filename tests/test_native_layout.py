import unittest

from coi_blueprint.layout import generate_from_dict


class NativeLayoutTests(unittest.TestCase):
    def test_native_snapshot_uses_stable_port_order_and_capacity(self):
        snapshot = {
            "schema": 1, "game_version": "0.8.9", "steam_build": "27648622",
            "save_version": 363, "library_version": 7, "transports": {"PipeT3": 450},
            "machines": {
                "source": {"rotations": [{"rot": 0, "l": 0, "r": 1, "b": 0, "t": 1,
                    "cells": [[0, 0], [1, 0], [0, 1], [1, 1]], "ports": [{"name": "Z", "dir": "Output", "shape": "IoPortShape_Pipe",
                               "x": 1, "y": 0, "z": 0, "dx": 1, "dy": 0}]}],
                    "recipes": {"make": {"inputs": {}, "outputs": {"Water": ["Z"]}}}},
                "sink": {"rotations": [{"rot": 0, "l": 0, "r": 1, "b": 0, "t": 1,
                    "cells": [[0, 0], [1, 0], [0, 1], [1, 1]], "ports": [{"name": "A", "dir": "Input", "shape": "IoPortShape_Pipe",
                               "x": 0, "y": 0, "z": 0, "dx": -1, "dy": 0}]}],
                    "recipes": {"use": {"inputs": {"Water": ["A"]}, "outputs": {}}}},
            },
            "research": [],
        }
        request = {
            "rectangle": {"width": 16, "length": 8, "height": 1},
            "rules": {"game_version": "0.8.9", "blueprint_save": 363,
                "product_shapes": {"Water": "IoPortShape_Pipe"},
                "prototype_snapshot": snapshot,
                "machines": [{"id": "source", "width": 2, "length": 2},
                              {"id": "sink", "width": 2, "length": 2}],
                "recipes": [{"id": "make", "machine": "source", "outputs": {"Water": 10}},
                            {"id": "use", "machine": "sink", "inputs": {"Water": 10}, "outputs": {"B": 1}}]},
            "targets": {"B": 1},
        }
        request["preferences"] = {"transport_tier": 3}
        result = generate_from_dict(request)
        self.assertTrue(result["report"]["valid"], result["report"])
        self.assertIsNotNone(result["blueprint_code"], result)
        self.assertEqual(result["blueprint"]["connections"][0]["flow"], 10.0)

    def test_height_two_is_preview_only(self):
        request = {
            "rectangle": {"width": 16, "length": 8, "height": 2},
            "rules": {"game_version": "0.8.9", "blueprint_save": 363,
                "product_shapes": {"A": "FlatConveyor"},
                "machines": [{"id": "m", "width": 1, "length": 1}],
                "recipes": [{"id": "r", "machine": "m", "outputs": {"A": 1}}]},
            "targets": {"A": 1},
        }
        result = generate_from_dict(request)
        self.assertIsNone(result["blueprint_code"])


if __name__ == "__main__":
    unittest.main()
