import sys

if len(sys.argv) > 1 and sys.argv[1] in ("mcp", "statusline"):
    from .helper import main as helper_main

    sys.exit(helper_main())

from .desktop import main

sys.exit(main())
