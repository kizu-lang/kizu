import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile


def main(compiler: Path) -> None:
    fixture = Path(__file__).resolve().parent / "fixtures" / "loop_helper_wrapper.kizu"
    env = os.environ.copy()
    env.setdefault("KIZU_LIB_DIR", str(fixture.parents[3] / "lib" / "kizu"))
    with tempfile.TemporaryDirectory(prefix="kizu-loop-helper-") as directory:
        executable = Path(directory) / "loop_helper_wrapper"
        subprocess.run(
            [compiler, "build", "--target", "native", "--opt", "-o", executable, fixture],
            check=True,
            env=env,
        )
        subprocess.run([executable], check=True)
        cases = (
            (["eof"], ""),
            (["bounds", "high"], "index is 1, length is 1"),
            (["literal", "mismatch", "case"], ""),
            (["bounds", "negative", "index", "case"], "index is -1, length is 1"),
        )
        for arguments, diagnostic in cases:
            result = subprocess.run([executable, *arguments], capture_output=True, text=True)
            aborted = result.returncode == -signal.SIGABRT if os.name == "posix" else result.returncode != 0
            if not aborted or diagnostic not in result.stderr:
                raise AssertionError((arguments, result.returncode, result.stderr))
            if not diagnostic and "index out of bounds" in result.stderr:
                raise AssertionError((arguments, result.returncode, result.stderr))


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
