"""Run the local Desktop Agent with settings loaded from the project .env file."""

from __future__ import annotations

import os

from dotenv import load_dotenv


def main() -> None:
    load_dotenv()

    import uvicorn

    uvicorn.run(
        "apps.desktop_agent.service:app",
        host="127.0.0.1",
        port=int(os.getenv("DESKTOP_AGENT_PORT", "8765")),
        log_level=os.getenv("LOG_LEVEL", "info").casefold(),
    )


if __name__ == "__main__":
    main()
