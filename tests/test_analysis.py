import unittest, time
from main import analyze_candles

class AnalysisTests(unittest.TestCase):
    def make_candles(self, end, n=100):
        return [{"time":end-(n-i)*60,"open":1+i*.0001,"close":1.0001+i*.0001,
                 "high":1.0002+i*.0001,"low":.9999+i*.0001} for i in range(n)]
    def test_old_candles_are_rejected(self):
        now=int(time.time())
        candles=self.make_candles(now-3600)
        with self.assertRaisesRegex(ValueError,"Vela atrasada"):
            analyze_candles(candles,now)
    def test_insufficient_candles_are_rejected(self):
        now=int(time.time())
        candles=self.make_candles(now-60,n=20)
        with self.assertRaisesRegex(ValueError,"55 velas"):
            analyze_candles(candles,now)
    def test_fresh_candles_return_valid_signal_state(self):
        now=int(time.time())
        # Last completed candle starts 60 seconds before the reference timestamp.
        candles=self.make_candles(now-60)
        result=analyze_candles(candles,now)
        self.assertIn(result["signal"],("COMPRA","VENTA","ESPERAR"))
        self.assertLessEqual(result["candleAgeSeconds"],120)

if __name__=="__main__": unittest.main()
