"""Serve Playwright's private build without touching the shared UI dist directory."""

import os
from pathlib import Path

import uvicorn

if __name__ == "__main__":
    home = Path(os.environ["QA_HOME"])
    os.environ["HOME"] = str(home)
    os.environ["DAHRI_HELPER_BIN"] = str(
        Path.cwd() / "packages/dahri-mac-helper/.build/debug/DahriHelperCLI"
    )

    from dahri_core.api.app import create_app

    app = create_app(port=47829, ui_dist_dir=home / "dist", enable_watcher=False, enable_steward=False)
    uvicorn.run(app, host="127.0.0.1", port=47829, access_log=False)
