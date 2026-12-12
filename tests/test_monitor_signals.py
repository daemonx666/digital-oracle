import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from digital_oracle import Observation as O
from digital_oracle.cards import align_series, cn_us_10y_spread_card, net_liquidity_card
from digital_oracle.cli import main
from digital_oracle.signals import SignalSources
from digital_oracle.snapshots import SnapshotResult


class ReliabilityTests(unittest.TestCase):
    def test_alignment_is_symmetric_across_missing_first_leg(self):
        a, b = [O("2026-12-08", 1)], [O("2026-12-07", 2)]
        self.assertEqual(align_series([a, b]), [("2026-12-08", (1, 2))])
        self.assertEqual(align_series([b, a]), [("2026-12-08", (2, 1))])

    def test_summary_uses_only_aligned_values(self):
        a = [O("2026-12-01", 1.7), O("2026-12-11", 2.1)]
        b = [O("2026-12-01", 4)]
        self.assertIn("CGB 10Y 1.70%", cn_us_10y_spread_card(a, b).context)
        for assets in (None, b):
            card = net_liquidity_card(a, b, assets)
            self.assertIn("1.7", card.context)
            self.assertNotIn("2.1", card.context)

    def test_expiry(self):
        sources = SignalSources()
        with patch("digital_oracle.signals.fetch_chart", side_effect=["first", "second"]), \
                patch("digital_oracle.cache.time.monotonic", return_value=0) as clock:
            self.assertEqual(sources.yahoo("ABC"), "first")
            clock.return_value = 299
            self.assertEqual(sources.yahoo("ABC"), "first")
            clock.return_value = 300
            self.assertEqual(sources.yahoo("ABC"), "second")

    def test_exit_code(self):
        result = SnapshotResult("gold", "", "", "", cards=[cn_us_10y_spread_card(
            [O("2020-01-01", 2)], [O("2020-01-01", 4)])])
        with patch("digital_oracle.snapshots.snapshot", return_value=result), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["snapshot", "gold", "--strict"]), 3)
            result.errors["gold"] = "down"
            self.assertEqual(main(["snapshot", "gold"]), 0)
            self.assertEqual(main(["snapshot", "gold", "--strict"]), 3)
