"""Récepteur des notifications d'alerte de Grafana (webhook) : le « canal d'astreinte » de la démo (module 13.6).

Chaque alerte reçue est ajoutée à /alertes/alertes.log (make obs-alerts l'affiche). Bibliothèque standard seulement.
"""
import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

LOG = "/alertes/alertes.log"


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        lines = []
        for al in body.get("alerts", []):
            status = "DÉCLENCHÉE" if al.get("status") == "firing" else "RÉSOLUE"
            lines.append(f"{time.strftime('%H:%M:%S')}  {status:<10} [{al['labels'].get('severity', '-')}] "
                         f"{al['labels'].get('alertname')}")
            if summary := al.get("annotations", {}).get("summary"):
                lines.append(f"           {summary}")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


HTTPServer(("0.0.0.0", 9095), Handler).serve_forever()
