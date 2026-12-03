from __future__ import annotations

import json
import sqlite3
import unittest

from kuma.cli import _identity_digest, _projection_from_row, build_parser
from kuma.migrations import apply_migration, status_snapshot
from kuma.projection import projection_record, route


def make_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
    PRAGMA foreign_keys=ON;
    CREATE TABLE sources(source_id TEXT PRIMARY KEY, platform TEXT NOT NULL);
    CREATE TABLE seeds(seed_id TEXT PRIMARY KEY, axis TEXT NOT NULL, lane TEXT NOT NULL,
                       y_dampen INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE targets(target_id INTEGER PRIMARY KEY, source_id TEXT NOT NULL, seed_id TEXT NOT NULL,
                         text_excerpt TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '');
    CREATE TABLE observations(obs_id INTEGER PRIMARY KEY, target_id INTEGER NOT NULL, seed_id TEXT NOT NULL,
       status TEXT NOT NULL DEFAULT 'PENDING', score REAL NOT NULL DEFAULT 0, y_raw REAL, y_dampened REAL,
       observed_at TEXT NOT NULL);
    INSERT INTO sources VALUES ('src','bsky');
    INSERT INTO seeds VALUES ('z','Z','resolve',1), ('y','Y','feel',1), ('x','X','act',1);
    INSERT INTO targets VALUES (1,'src','z','signal','https://example.test');
    INSERT INTO targets VALUES (2,'src','y','signal y','https://example.test');
    INSERT INTO targets VALUES (3,'src','x','signal x','https://example.test');
    INSERT INTO observations VALUES (1,1,'z','SCORED',0.8,NULL,NULL,'2026-01-01T00:00:00Z');
    INSERT INTO observations VALUES (2,1,'z','SCORED',0.9,NULL,NULL,'2026-01-02T00:00:00Z');
    INSERT INTO observations VALUES (3,2,'y','SCORED',0.8,0.8,0.2,'2026-01-01T00:00:00Z');
    INSERT INTO observations VALUES (4,3,'x','PENDING',0,NULL,NULL,'2026-01-01T00:00:00Z');
    """)
    return conn


class MigrationTests(unittest.TestCase):
    def test_migration_idempotent_backfills_raw_coordinates(self):
        conn = make_db()
        apply_migration(conn)
        apply_migration(conn)
        self.assertEqual(conn.execute("SELECT inner_z FROM observations WHERE obs_id=1").fetchone()[0], 0.8)
        self.assertAlmostEqual(conn.execute("SELECT outer_z FROM observations WHERE obs_id=2").fetchone()[0], 0.58)
        self.assertEqual(status_snapshot(conn)["null_coord_rows"], 0)
        self.assertIn("kuma_effective_inner_y", {r[1] for r in conn.execute("PRAGMA table_info(kuma_projections)")})
        self.assertTrue(conn.execute("PRAGMA foreign_key_list(kuma_projections)").fetchall())

    def test_transaction_rolls_back_on_invalid_schema(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE observations(obs_id INTEGER PRIMARY KEY)")
        with self.assertRaises(RuntimeError):
            apply_migration(conn)
        self.assertEqual({r[1] for r in conn.execute("PRAGMA table_info(observations)")}, {"obs_id"})


class ProjectionTests(unittest.TestCase):
    def test_y_native_and_effective_floats_are_both_retained(self):
        routed = route((0.65, 0.85, 0.1), (0.2, 0.8, 0.3), y_dampen=0.25)
        record = projection_record(routed)
        self.assertEqual(record["native"]["inner_xyz"], [0.65, 0.85, 0.1])
        self.assertEqual(record["routed"]["inner_xyz"], [0.65, 0.2125, 0.1])
        self.assertEqual(record["routed"]["outer_xyz"], [0.2, 0.2, 0.3])
        self.assertIn("inner", record["bagua"])
        self.assertIn("outer", record["bagua"])
        self.assertIn("hex", record)

    def test_projection_record_is_json_round_trip_safe(self):
        record = projection_record(route((0.2, 0.8, 0.2), (0.7, 0.3, 0.2)))
        self.assertEqual(json.loads(json.dumps(record)), record)

    def test_four_y_sensitive_bagua_shapes_preserve_native_and_routed_states(self):
        # The raw shape and the Y-dampened routing result are both evaluated;
        # labels are deliberately absent because registers describe structure.
        cases = (
            # Native register, routed register, native/effective six-bit hex.
            ((0.1, 0.85, 0.1), "KAN", "KUN", 18, 0),
            ((0.1, 0.85, 0.85), "XUN", "GEN", 27, 9),
            ((0.85, 0.85, 0.1), "DUI", "ZHEN", 54, 36),
            ((0.85, 0.85, 0.85), "QIAN", "LI", 63, 45),
        )
        for coords, native_register, routed_register, native_hex, routed_hex in cases:
            with self.subTest(native_register=native_register):
                native = route(coords, coords, y_dampen=1.0)
                routed = route(coords, coords, y_dampen=0.25)
                self.assertEqual(native.inner_register, native_register)
                self.assertEqual(native.outer_register, native_register)
                self.assertEqual(native.hex_code, native_hex)
                self.assertEqual(routed.inner_register, routed_register)
                self.assertEqual(routed.outer_register, routed_register)
                self.assertEqual(routed.hex_code, routed_hex)
                self.assertEqual(routed.inner, coords)
                self.assertEqual(routed.outer, coords)
                self.assertAlmostEqual(routed.effective_inner[1], coords[1] * 0.25)
                self.assertAlmostEqual(routed.effective_outer[1], coords[1] * 0.25)
                record = projection_record(routed)
                self.assertEqual(record["native"]["inner_xyz"], list(coords))
                self.assertEqual(record["routed"]["inner_xyz"][1], coords[1] * 0.25)
                self.assertEqual(record["bagua"]["inner"]["register"], routed_register)
                self.assertEqual(record["hex"]["code"], routed_hex)

    def test_only_explicit_all_zero_routes_bucket_nine(self):
        self.assertEqual(route((0, 0, 0), (0, 0, 0)).bucket, 9)
        self.assertNotEqual(route((0, 0, 0.001), (0, 0, 0)).bucket, 9)

    def test_invalid_coordinate_length_rejected(self):
        with self.assertRaises(ValueError):
            route((0, 0), (0, 0, 0))

    def test_identity_digest_changes_with_projection_floats(self):
        a = projection_record(route((0.2, 0.8, 0.2), (0.7, 0.3, 0.2)))
        b = projection_record(route((0.2, 0.81, 0.2), (0.7, 0.3, 0.2)))
        self.assertNotEqual(_identity_digest(a, observation_id=1, lane="feel"),
                            _identity_digest(b, observation_id=1, lane="feel"))


class CliParserTests(unittest.TestCase):
    def test_options_after_subcommand_parse(self):
        args = build_parser().parse_args(["--data-root", "/tmp/data", "project", "--limit", "5", "--format", "json"])
        self.assertEqual(args.data_root.as_posix(), "/tmp/data")
        self.assertEqual(args.limit, 5)
        self.assertEqual(args.format, "json")

    def test_options_before_subcommand_parse(self):
        args = build_parser().parse_args(["--format", "json", "status"])
        self.assertEqual(args.format, "json")


if __name__ == "__main__":
    unittest.main()
