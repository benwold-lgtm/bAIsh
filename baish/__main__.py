"""Entry point — interactive shell or one-shot query."""

import sys
from .shell import BAIshShell


def main() -> None:
    shell = BAIshShell()

    if len(sys.argv) > 1:
        # One-shot: baish "show me disk usage"
        shell.one_shot(" ".join(sys.argv[1:]))
    else:
        # Interactive REPL
        shell.run()


if __name__ == "__main__":
    main()
