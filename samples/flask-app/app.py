import os
import platform

from flask import Flask, request, url_for

app = Flask(__name__)


@app.get("/")
def index():
    return {
        "app": "flask-sample",
        "message": os.environ.get("GREETING", "Hello from Flask on pyapps"),
        "python": platform.python_version(),
        "scheme": request.scheme,
        "health_url": url_for("health", _external=True),
    }


@app.get("/health")
def health():
    return {"status": "ok"}
