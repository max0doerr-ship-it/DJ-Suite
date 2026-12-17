"""Start QueSet. `QueSet --cli [--write] PATH ...` runs without the window."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()   # needed for the worker processes in the Windows .exe
    if len(sys.argv) > 1 and sys.argv[1] == "--cli":
        from queset.cli import main as cli_main

        sys.exit(cli_main(sys.argv[2:]))
    from queset.app import main

    main()
