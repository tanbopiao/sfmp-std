"""sfmp-std 命令行入口（委托包 __init__ 的 main，避免循环导入）。"""

import sys

from sfmp_std import main

if __name__ == "__main__":
    sys.exit(main())
