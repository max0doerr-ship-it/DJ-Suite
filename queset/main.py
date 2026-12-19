"""Start QueSet. `QueSet --cli [--write] PATH ...` runs without the window; `QueSet --web` serves QueSet as a page
(DJ Suite's Cues tab, or a browser on its own)."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()   # needed for the worker processes in the Windows .exe
    if len(sys.argv) > 1 and sys.argv[1] == "--cli":
        from queset.cli import main as cli_main

        sys.exit(cli_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "--web":
        if sys.stdout is None:     # the windowless .exe or pythonw: nowhere to print
            import os
            sys.stdout = sys.stderr = open(os.devnull, "w")
        from queset.web import main as web_main

        sys.exit(web_main(sys.argv[2:]))
    from queset.app import main

    main()
