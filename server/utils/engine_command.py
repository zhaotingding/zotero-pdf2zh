"""Select the installed engine's Python and the fork's layout hooks."""

import os
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.environment_lifecycle import pdf2zh_next_prefix, python_for_invocation_prefix
from utils.table_runtime import prepare_table_runtime_command


def prepare_engine_command(command, environment):
    prepared = prepare_table_runtime_command(command)
    if prepared != command:
        return prepared  # table_runner also installs the fork's text layout filter
    prefix = pdf2zh_next_prefix(command)
    if Path(prefix[-1]).stem.lower() != "pdf2zh_next":
        return command
    python = python_for_invocation_prefix(prefix, environment)
    if python is None:
        return command
    flags = prefix[1:-2] if prefix[-2:] == ["-m", "pdf2zh_next"] else []
    return [str(python), *flags, str(Path(__file__).with_name("text_layout.py")), *command[len(prefix):]]


if __name__ == "__main__":
    # Docker runs this file with the interpreter beside the installed engine.
    args = prepare_engine_command([sys.executable, "-m", "pdf2zh_next", *sys.argv[1:]], os.environ)
    os.execv(args[0], args)
