"""Run with python3 -ISB in the fresh snapshot, compiling its sources on import."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tomli
from tests.test_error import TestError  # noqa: F401  (upstream unittest cases)


class BackupPolicy(unittest.TestCase):
    def test_retention_in_seconds(self):
        with Path("retention.toml").open("rb") as stream:
            policy = tomli.load(stream)
        self.assertEqual(policy, {"backups": {"keep": [86400, 172800]}})

    def test_do_not_consume_unknown_units(self):
        with self.assertRaises(tomli.TOMLDecodeError):
            tomli.loads("keep = 24hoursx")


if __name__ == "__main__":
    unittest.main(verbosity=2)
