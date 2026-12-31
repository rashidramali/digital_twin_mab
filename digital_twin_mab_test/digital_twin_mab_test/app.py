# --- diagnostics bootstrap: install crash/exception logging before app code ---
import os as _diag_os
import sys as _diag_sys

_diag_dir = _diag_os.path.dirname(_diag_os.path.abspath(__file__))
if _diag_dir not in _diag_sys.path:
    _diag_sys.path.insert(0, _diag_dir)
import app_diagnostics  # noqa: E402

app_diagnostics.install_diagnostics()
# --- end diagnostics bootstrap ---

import logging
import os
import threading
import time

from flask import Flask
from databricks import sql
from databricks.sdk.core import Config

log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)

# The table the 3D page reads. Change this to your own catalog and schema.
TAG_TABLE = "digital_twin.mab_1.tag_readings"

# One query result is reused for this many seconds, so several open pages share one warehouse query.
CACHE_SECONDS = 5

app = Flask(__name__)
cfg = Config()


def run_query(query):
    with sql.connect(
        server_hostname=cfg.host,
        http_path=f"/sql/1.0/warehouses/{os.getenv('DATABRICKS_WAREHOUSE_ID')}",
        credentials_provider=lambda: cfg.authenticate,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(query)
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]


def read_tags():
    # Latest value per tag. Works whether the table keeps one row per tag or a full history.
    rows = run_query(f"""
        SELECT tag,
               max_by(value, updated_at)    AS value,
               unix_millis(max(updated_at)) AS ts
        FROM {TAG_TABLE}
        GROUP BY tag
    """)
    return {
        r["tag"]: {
            "value": None if r["value"] is None else float(r["value"]),
            "ts": None if r["ts"] is None else int(r["ts"]),
        }
        for r in rows
    }


_cache = {"at": 0.0, "data": None}
_cache_lock = threading.Lock()


@app.route('/')
def home():
    return app.send_static_file('index.html')


@app.route('/api/tags')
def tags():
    with _cache_lock:
        if _cache["data"] is None or time.time() - _cache["at"] > CACHE_SECONDS:
            try:
                _cache["data"] = read_tags()
                _cache["at"] = time.time()
            except Exception as e:
                logging.exception("Reading %s failed", TAG_TABLE)
                return {"error": str(e)}, 500
        return {"tags": _cache["data"], "server_ms": int(time.time() * 1000)}


@app.route('/api/ping')
def ping():
    return {"rows": run_query(
        "SELECT CAST(current_timestamp() AS STRING) AS now, current_user() AS who"
    )}


if __name__ == '__main__':
    host = os.getenv('FLASK_RUN_HOST', '0.0.0.0')
    port = int(os.getenv('FLASK_RUN_PORT', 8000))

    # Debug mode is off by default; set FLASK_DEBUG=1 to enable it for local development.
    app.run(host=host, port=port)
    print(f"Flask app running on http://{host}:{port}")
