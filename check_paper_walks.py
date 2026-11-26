"""运行清单 verify 入口：原完整回归 + 纸本走览补录的 HTTP 核验。

先以模块方式执行原回归 check_project.main()（保留其汇总与退出码语义，
不触发它的 SystemExit），再运行 tests 下的完整 unittest 套件（含
tests.test_supplements 的 HTTP 核验）。任一环节失败即以非零状态退出。
"""

import sys
import unittest

import check_project


def main() -> int:
    original_code = check_project.main()
    if original_code != 0:
        return original_code

    suite = unittest.defaultTestLoader.discover('tests', top_level_dir='.')
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(
        f'SUPPLEMENT SUMMARY total={result.testsRun} failures={len(result.failures)} '
        f'errors={len(result.errors)} result={"PASS" if result.wasSuccessful() else "FAIL"}'
    )
    return 0 if result.wasSuccessful() and result.testsRun > 0 else 1


if __name__ == '__main__':
    sys.exit(main())
