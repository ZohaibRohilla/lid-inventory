"""
Production WSGI entry point for Railway deployment.
"""
import os
from app import app

if __name__ == "__main__":
    # Get port from environment variable or default to 5000
    port = int(os.environ.get("PORT", 5000))
    # Flask will bind to 0.0.0.0 to be accessible from outside
    app.run(host="0.0.0.0", port=port, debug=False)
