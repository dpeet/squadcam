"""Entry point: `uv run backend` (or `python -m squadcam_backend`).

Reads host/port from SQUADCAM_HOST / SQUADCAM_PORT-style env, falling back to sensible dev
defaults. Uvicorn serves the FastAPI app (which starts the scanner + worker).
"""

from __future__ import annotations

import os


def main() -> None:
    import uvicorn

    uvicorn.run(
        "squadcam_backend.app:app",
        host=os.environ.get("SQUADCAM_HOST", "0.0.0.0"),
        port=int(os.environ.get("SQUADCAM_PORT", "8000")),
        reload=False,
    )


if __name__ == "__main__":
    main()
