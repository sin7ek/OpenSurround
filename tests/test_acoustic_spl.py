import io
import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import wave
import numpy as np
from acoustic_spl import (RATE, calibration_offset, factory_offset_candidate,
                          weighting_db, measure_spl, reference_noise_wav,
                          reference_offset)


class TestSPL(unittest.TestCase):
    def setUp(self):
        self.profile = {"points": [[10, 0], [1000, 0], [24000, 0]]}
        self.t = np.arange(RATE) / RATE

    def test_explicit_anchor(self):
        self.assertAlmostEqual(factory_offset_candidate(-1.303, 24, 94), 119.303)
        self.assertAlmostEqual(calibration_offset(94, -25.303), 119.303)
        with self.assertRaises(ValueError):
            calibration_offset(94, 1)

    def test_1khz_and_energy(self):
        x = .1*np.sqrt(2)*np.sin(2*np.pi*1000*self.t)
        m = measure_spl(x, self.profile, 100)
        for level in m["levels"].values():
            self.assertAlmostEqual(level, 80., places=6)
        repeat = measure_spl(np.tile(x, 2), self.profile, 100)
        self.assertAlmostEqual(repeat["levels"]["LAeq_db"], 80., places=6)

    def test_weighting_low_frequency(self):
        self.assertAlmostEqual(float(weighting_db(100, "A")), -19.14, delta=.15)
        self.assertAlmostEqual(float(weighting_db(100, "C")), -.30, delta=.15)
        x = .1*np.sqrt(2)*np.sin(2*np.pi*100*self.t)
        m = measure_spl(x, self.profile, 100)["levels"]
        self.assertAlmostEqual(m["LAeq_db"], 60.86, delta=.15)
        self.assertAlmostEqual(m["LCeq_db"], 79.7, delta=.15)

    def test_mic_correction(self):
        profile = {"points": [[10, 3], [1000, 3], [24000, 3]]}
        x = .1*np.sqrt(2)*np.sin(2*np.pi*1000*self.t)
        self.assertAlmostEqual(measure_spl(x, profile, 100)["levels"]["LZeq_db"], 83.)

    def test_reject_bad_and_clipped(self):
        for x in (np.ones(RATE), np.full(RATE, np.nan), np.zeros(2)):
            with self.assertRaises(ValueError):
                measure_spl(x, self.profile, 100)
        self.assertIsNone(measure_spl(np.zeros(RATE), self.profile, 100)["levels"]["LAeq_db"])

    def test_reference_wav(self):
        for level in (-40, -35, -30):
            for kind in ("left", "right", "mono"):
                data, stats = reference_noise_wav(kind, level)
                with wave.open(io.BytesIO(data)) as w:
                    self.assertEqual(w.getframerate(), RATE)
                    x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, 2)
                self.assertAlmostEqual(stats["actual_rms_dbfs"], level, delta=.01)
                self.assertLess(stats["actual_peak_dbfs"], -12)
                if kind == "mono":
                    np.testing.assert_array_equal(x[:, 0], x[:, 1])
                else:
                    self.assertFalse(x[:, 1 if kind == "left" else 0].any())
                y = x[:, 1 if kind == "right" else 0].astype(float)
                f = np.fft.rfftfreq(len(y), 1/RATE)
                power = np.abs(np.fft.rfft(y))**2
                self.assertGreater(power[(f >= 500) & (f <= 2000)].sum()/power.sum(), .995)
        with self.assertRaises(ValueError):
            reference_noise_wav("left", -20)

    def test_reference_offset(self):
        self.assertAlmostEqual(reference_offset(75, -30), 0)
        self.assertAlmostEqual(reference_offset(55, -40), -10)
        self.assertAlmostEqual(reference_offset(58, -30), -17)


if __name__ == "__main__":
    unittest.main()
