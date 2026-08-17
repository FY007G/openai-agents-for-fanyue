"""Entry point — bootstrap config, clients, and start FastAPI server."""
import logging
import os

from dotenv import load_dotenv

load_dotenv()

import uvicorn

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - [%(filename)s:%(lineno)d] - %(message)s",
)
logger = logging.getLogger(__name__)


def main():
    from src.agent_core.phoenix_setup import init as phoenix_init
    phoenix_init()

    from src.api.app import app

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "9876"))

    logger.info(f"Starting AI Sales Chatbot on {host}:{port}")
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
