"""具名、逐測試計時的 unittest discovery；參數沿用 unittest discover（見 --help）。

uv run --isolated --no-project --with-requirements tests/requirements.txt \
    python3 -B tests/run_tests.py

START 立即 flush，外層中止時仍能找出最後開始的測試；TIME 包含 setUp、tearDown 和 cleanup。
不替測試加 timeout，不改 skip／失敗判定，也不安裝任何工具。
"""
import sys
import time
import unittest
from pathlib import Path


class TimedResult(unittest.TextTestResult):
    def startTest(self, test):
        self.started = time.perf_counter()
        self.stream.writeln(f"START {test.id()}")
        self.stream.flush()
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        self.stream.writeln(f"TIME {time.perf_counter() - self.started:.3f}s {test.id()}")
        self.stream.flush()


class TimedRunner(unittest.TextTestRunner):
    resultclass = TimedResult


def main():
    unittest.main(module=None, testRunner=TimedRunner,
                  argv=[sys.argv[0], "discover", "-s", str(Path(__file__).resolve().parent),
                        "-v", *sys.argv[1:]])


if __name__ == "__main__":
    main()
