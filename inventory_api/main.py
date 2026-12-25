"""Entry point. AppSail tells the app which port to listen on."""
import os

import uvicorn

from api import create_app
from store import store_for_request

app = create_app(store_for_request)

if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("X_ZOHO_CATALYST_LISTEN_PORT", "9000")),
    )
