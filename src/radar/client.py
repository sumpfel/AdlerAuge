"""Gets the targets from the radar website (radar_web.py)."""

import json
import urllib.request

HTTP_PORT = 8080
STATE_URL = f"http://localhost:{HTTP_PORT}/state"


def get_state(url: str = STATE_URL) -> dict:
    """See Tracker.state(). Raises OSError if the website does not run."""
    with urllib.request.urlopen(url, timeout=2) as reply:
        return json.load(reply)
