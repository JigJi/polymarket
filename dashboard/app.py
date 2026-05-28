"""Flask dashboard server — matches trade_crypto / trade_forex visual style."""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from flask import Flask, render_template
from dashboard.api import api_bp

app = Flask(__name__)
app.register_blueprint(api_bp, url_prefix="/api")


@app.route("/")
def index():
    return render_template("index.html")


if __name__ == "__main__":
    import state_db
    state_db.init_db()
    app.run(host="0.0.0.0", port=5760, debug=False)
