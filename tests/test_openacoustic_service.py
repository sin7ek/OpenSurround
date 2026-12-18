import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"))
from install_openacoustic_service import build_unit, install_unit


class ServiceTests(unittest.TestCase):
    def test_unit(self):
        home = Path("/home/lab user")
        unit = build_unit(home/"checkout", home/"venv/bin/python", "192.168.1.10", 8099,
                          home/"password", home/"measurements", home/"ha%$settings")
        self.assertIn('WorkingDirectory=/home/lab user/checkout', unit)
        self.assertIn('ExecStart=:"/home/lab user/venv/bin/python"', unit)
        self.assertIn('"--data-dir" "/home/lab user/measurements"', unit)
        self.assertIn('ha%%$settings', unit)
        self.assertIn("WantedBy=default.target", unit)
        self.assertIn("KillMode=control-group", unit)
        self.assertNotIn("opensurround-dashboard", unit)
        self.assertNotIn("User=root", unit)

    def test_bind_and_port_validation(self):
        p = Path("/tmp")
        for host, port in (("0.0.0.0", 8099), ("8.8.8.8", 8099), ("127.0.0.1", 80)):
            with self.assertRaises(ValueError):
                build_unit(p, p, host, port, p, p, p)

    def test_install_idempotence_and_unmanaged_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            data = p/"measurements"
            data.mkdir()
            (data/"sample.json").write_text("unchanged")
            path = p/"systemd/user/openacoustic-lab.service"
            unit = build_unit(p, p/"python", "127.0.0.1", 8099, p/"password", data, p/"ha")
            install_unit(path, unit)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            stamp = path.stat().st_mtime_ns
            install_unit(path, unit)
            self.assertEqual(path.stat().st_mtime_ns, stamp)
            self.assertEqual((data/"sample.json").read_text(), "unchanged")
            path.write_text("[Unit]\nDescription=Custom service\n")
            with self.assertRaises(ValueError):
                install_unit(path, unit)
            self.assertIn("Custom service", path.read_text())


if __name__ == "__main__":
    unittest.main()
