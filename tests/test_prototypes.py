import unittest

from coi_blueprint.prototypes import validate_snapshot


class TransportGeometryTests(unittest.TestCase):
    def setUp(self):
        self.pipe = dict(can_go_up_down=True, z_step_length=0, needs_pillars=True,
                         needs_pillars_at_ground=True, max_pillar_support_radius=4, max_pillar_height=6)
        self.snapshot = dict(schema=1, game_version="test", steam_build="1234",
                             save_version=1, library_version=7, machines={}, research=[],
                             transports={"pipe": 100}, transport_geometry={"pipe": self.pipe})

    def test_old_snapshot_does_not_gain_geometry(self):
        del self.snapshot["transport_geometry"]
        validate_snapshot(self.snapshot)
        self.assertNotIn("transport_geometry", self.snapshot)

    def test_exported_rise_modes(self):
        geometry = self.snapshot["transport_geometry"]
        for name, step in (("ramp", 2), ("flat", 2**31 - 1)):
            self.snapshot["transports"][name] = 50
            geometry[name] = dict(self.pipe, z_step_length=step, can_go_up_down=name == "ramp",
                                  needs_pillars_at_ground=False)
        validate_snapshot(self.snapshot)

    def test_geometry_must_cover_the_same_transports(self):
        for bad in (None, {}, {"other": self.pipe}, {"pipe": None}):
            with self.subTest(geometry=bad), self.assertRaisesRegex(ValueError, "transport_geometry"):
                validate_snapshot(dict(self.snapshot, transport_geometry=bad))

    def test_malformed_pillar_and_rise_rules(self):
        for key, value in (("can_go_up_down", 1), ("can_go_up_down", False),
                           ("needs_pillars", False), ("needs_pillars_at_ground", "true"),
                           ("z_step_length", -1), ("z_step_length", 2**31),
                           ("max_pillar_support_radius", True), ("max_pillar_support_radius", -1),
                           ("max_pillar_height", 0), ("max_pillar_height", 3.5)):
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "transport_geometry"):
                invalid = self.pipe | {key: value}
                validate_snapshot(dict(self.snapshot, transport_geometry={"pipe": invalid}))

    def test_column_heights_cover_each_position_and_reach_the_reported_top(self):
        views = [dict(rot=i, l=0, r=1, b=0, t=0, cells=[[0, 0]], ports=[],
                      top_z_exclusive=3, column_heights=[3, 0]) for i in range(4)]
        self.snapshot["machines"]["m"] = dict(rotations=views, recipes={})
        validate_snapshot(self.snapshot)
        for heights in ([3], [3, -1], [3, True], [1, 0], [4, 0]):
            with self.subTest(heights=heights), self.assertRaisesRegex(ValueError, "column_heights"):
                views[0]["column_heights"] = heights
                validate_snapshot(self.snapshot)

    def test_highest_occupied_level_is_pose_independent(self):
        views = [dict(rot=i, l=0, r=0, b=0, t=0, cells=[[0, 0]], ports=[]) for i in range(4)]
        self.snapshot["machines"]["m"] = dict(rotations=views, recipes={})
        validate_snapshot(self.snapshot)
        for view in views:
            view["top_z_exclusive"] = 3
        mirrors = [dict(view) for view in views]
        self.snapshot["machines"]["m"]["reflections"] = mirrors
        validate_snapshot(self.snapshot)
        for invalid in (4, 0, False, None):
            with self.subTest(height=invalid), self.assertRaisesRegex(ValueError, "top_z_exclusive"):
                mirrors[0]["top_z_exclusive"] = invalid
                validate_snapshot(self.snapshot)
        del mirrors[0]["top_z_exclusive"]
        with self.assertRaisesRegex(ValueError, "top_z_exclusive"):
            validate_snapshot(self.snapshot)
