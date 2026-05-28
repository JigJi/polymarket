"""Dashboard server — designed for Windows Scheduled Task (on boot)."""
import state_db
state_db.init_db()

from dashboard.app import app

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5760, debug=False)
