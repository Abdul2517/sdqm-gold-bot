import unittest
from datetime import datetime

from sdqm.execution.safety import LiveAccountError
from sdqm.mt5.adapter import MT5Broker
from sdqm.settings import Settings
from tests.fake_mt5 import FakeMT5


def connected(**kw):
    fake = FakeMT5(**kw)
    b = MT5Broker(Settings(), mt5_module=fake)
    b.connect()
    return b, fake


class AdapterTests(unittest.TestCase):
    def test_connects_to_a_demo_account(self):
        b, fake = connected()
        self.assertEqual(b.symbol, "XAUUSD")
        self.assertEqual(b.server_name, "Exness-Trial")
        self.assertTrue(b.is_connected())

    def test_refuses_real_and_contest_accounts(self):
        for mode in (1, 2):
            with self.assertRaises(LiveAccountError):
                MT5Broker(Settings(), mt5_module=FakeMT5(trade_mode=mode)).connect()

    def test_initialize_failure_is_a_clear_error(self):
        with self.assertRaises(RuntimeError):
            MT5Broker(Settings(), mt5_module=FakeMT5(init_ok=False)).connect()

    def test_credentials_are_passed_through_when_given(self):
        fake = FakeMT5()
        MT5Broker(Settings(mt5_login=5, mt5_password="pw", mt5_server="S"), mt5_module=fake).connect()
        self.assertEqual(fake.init_kwargs, {"login": 5, "password": "pw", "server": "S"})

    def test_symbol_with_a_broker_suffix_is_resolved(self):
        fake = FakeMT5()
        b = MT5Broker(Settings(symbol="XAUUSDm"), mt5_module=fake)
        b.connect()
        self.assertEqual(b.symbol, "XAUUSD")

    def test_symbol_specification_is_read_from_the_broker(self):
        b, _ = connected()
        s = b.symbol_spec()
        self.assertEqual((s.tick_size, s.tick_value_loss, s.contract_size, s.volume_min, s.volume_max, s.volume_step, s.digits, s.stops_level_points),
                         (0.001, 0.1, 100.0, 0.01, 200.0, 0.01, 3, 50))

    def test_market_data(self):
        b, _ = connected()
        q = b.quote()
        self.assertAlmostEqual(q.spread, 0.2)
        df = b.rates("M15", 50)
        self.assertEqual(len(df), 50)
        self.assertEqual(list(df.columns), ["time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume"])
        self.assertTrue(df["time"].is_monotonic_increasing)
        rng = b.rates_range("M15", datetime(2023, 11, 14, 22, 0), datetime(2023, 11, 15, 22, 0))
        self.assertIsNotNone(rng)

    def test_order_request_carries_sl_tp_magic_and_filling_mode(self):
        b, fake = connected(filling_mode=2)
        res = b.send_market_order("buy", 0.23, 3996.0, 4012.0, "SDQM")
        self.assertTrue(res.ok)
        req = fake.requests[-1]
        self.assertEqual((req["sl"], req["tp"], req["volume"], req["magic"], req["price"]), (3996.0, 4012.0, 0.23, 770011, 4000.2))
        self.assertEqual(req["type_filling"], fake.ORDER_FILLING_IOC)
        b2, fake2 = connected(filling_mode=0)
        b2.send_market_order("sell", 0.1, 4004.0, 3988.0)
        self.assertEqual(fake2.requests[-1]["type_filling"], fake2.ORDER_FILLING_RETURN)
        self.assertEqual(fake2.requests[-1]["price"], 4000.0)

    def test_an_order_without_stops_is_never_sent(self):
        b, fake = connected()
        self.assertFalse(b.send_market_order("buy", 0.1, 0, 4012.0).ok)
        self.assertFalse(b.send_market_order("buy", 0.1, 3996.0, None).ok)
        self.assertEqual(fake.requests, [])

    def test_orders_are_blocked_if_the_account_turns_out_to_be_real(self):
        b, fake = connected()
        fake.trade_mode = 2
        with self.assertRaises(LiveAccountError):
            b.send_market_order("buy", 0.1, 3996.0, 4012.0)
        with self.assertRaises(LiveAccountError):
            b.modify_levels(1, 3997.0, 4012.0)
        self.assertEqual(fake.requests, [])

    def test_rejected_order_is_reported(self):
        b, _ = connected(retcode=10006)
        res = b.send_market_order("buy", 0.1, 3996.0, 4012.0)
        self.assertFalse(res.ok)
        self.assertEqual(res.retcode, 10006)

    def test_positions_and_close_and_modify(self):
        b, fake = connected()
        b.send_market_order("buy", 0.1, 3996.0, 4012.0)
        pos = b.positions()
        self.assertEqual((len(pos), pos[0].side, pos[0].sl, pos[0].tp), (1, "buy", 3996.0, 4012.0))
        self.assertTrue(b.modify_levels(pos[0].ticket, 3998.0, 4012.0))
        self.assertEqual(fake.requests[-1]["action"], fake.TRADE_ACTION_SLTP)
        self.assertTrue(b.close_position(777).ok)
        self.assertEqual(fake.requests[-1]["type"], fake.ORDER_TYPE_SELL)

    def test_missing_metatrader_package_gives_a_clear_message(self):
        import sys
        saved = sys.modules.pop("MetaTrader5", None)
        sys.modules["MetaTrader5"] = None      # makes `import MetaTrader5` raise ImportError
        try:
            with self.assertRaises(RuntimeError) as ctx:
                MT5Broker(Settings()).connect()
            self.assertIn("pip install MetaTrader5", str(ctx.exception))
        finally:
            sys.modules.pop("MetaTrader5", None)
            if saved is not None:
                sys.modules["MetaTrader5"] = saved

    def test_deals_and_reconnect(self):
        b, fake = connected()
        deals = b.deals_since(datetime(2023, 11, 1))
        self.assertAlmostEqual(deals[0]["profit"], -10.5)
        fake.connected = False
        self.assertFalse(b.is_connected())
        self.assertTrue(b.reconnect())


if __name__ == "__main__":
    unittest.main()
