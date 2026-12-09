"""Entry point for the packaged desktop app."""
import multiprocessing
import sys

from app.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()  # required for frozen apps on Windows/macOS
    # A windowed app has no console; give stray prints somewhere to go.
    if sys.stdout is None:
        import io
        sys.stdout = sys.stderr = io.StringIO()
    main()
