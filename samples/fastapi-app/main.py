import os
import platform

from fastapi import FastAPI, Request

app = FastAPI(title="pyapps FastAPI sample", root_path=os.environ.get("PYAPPS_ROOT_PATH", ""))


@app.get("/")
async def index(request: Request):
    return {
        "app": "fastapi-sample",
        "message": os.environ.get("GREETING", "Hello from FastAPI on pyapps"),
        "python": platform.python_version(),
        "health_url": str(request.url_for("health")),
    }


@app.get("/health")
async def health():
    return {"status": "ok"}
