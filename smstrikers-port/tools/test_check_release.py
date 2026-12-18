import unittest
from check_release import inspect, required


class ReleaseTests(unittest.TestCase):
    def test_layouts(self):
        for platform in ("windows-x86_64", "macos-arm64", "macos-x86_64", "macos-intel-app", "linux-arm64",
                         "linux-x86_64", "macos-big-sur", "switch"):
            with self.subTest(platform=platform):
                files = {name: 1 for name in required(platform)}
                inspect(platform, files.items())
                files[next(iter(files))] = 0
                with self.assertRaises(ValueError):
                    inspect(platform, files.items())

    def test_app_has_no_loose_helper(self):
        files = [(name, 1) for name in required("macos-intel-app")]
        with self.assertRaises(ValueError):
            inspect("macos-intel-app", files + [("Strikers Launcher.app/Contents/Helpers/MatchLab", 1)])

    def test_private_or_unsafe_entries(self):
        files = [(name, 1) for name in required("windows-x86_64")]
        for bad in ("game.ISO", r"folder\controllers.bin", "user/match-history/a.txt",
                    "game.RVZ", "../other", ".env.production", "user/strikers.ini",
                    "strikers.exe", "switch/strikers/boot.dol", "relay-host.pass", "relay-guest.pass"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                inspect("windows-x86_64", files+[(bad, 1)])


if __name__ == "__main__":
    unittest.main()
