"""The chess arena: whoever uses the page plays White against Stockfish at a stated strength.

    python evals/arena/serve.py [--elo 1800] [--port 8710]

The opponent is the real engine, held to that rating by its own UCI_Elo setting; a second engine at full strength only
fills the evaluation bar. Finished games are kept in `GAMES`."""
from __future__ import annotations

import argparse
import http.server
import json
import subprocess
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXE = Path.home() / ".skyhand" / "engines" / "stockfish" / "stockfish.exe"
GAMES: list[dict] = []
MOVES: list[str] = []


class Uci:
    def __init__(self, **options):
        self.p = subprocess.Popen([str(EXE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                  bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.lock = threading.Lock()
        for k, v in options.items():
            self.say(f"setoption name {k} value {v}")
        self.say("isready")
        self.until("readyok")

    def say(self, line: str) -> None:
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()

    def until(self, word: str) -> tuple[str, str]:
        info = ""
        while line := self.p.stdout.readline():
            if line.startswith(word):
                return line.strip(), info
            if " score " in line:
                info = line
        raise RuntimeError("the engine stopped")

    def ask(self, fen: str, ms: int) -> tuple[str, dict]:
        with self.lock:
            self.say(f"position fen {fen}")
            self.say(f"go movetime {ms}")
            best, info = self.until("bestmove")
        w = info.split()
        i = w.index("score") if "score" in w else -1
        sign = 1 if fen.split()[1] == "w" else -1  # said from White's side
        return best.split()[1], ({w[i + 1]: sign * int(w[i + 2])} if i >= 0 else {})


def server(elo: int = 1800, port: int = 0) -> http.server.ThreadingHTTPServer:
    rival, judge = Uci(UCI_LimitStrength="true", UCI_Elo=elo), Uci()

    class Page(http.server.SimpleHTTPRequestHandler):
        extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript"}

        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(HERE), **k)

        def do_GET(self):
            if self.path.startswith("/setup"):
                return self.reply({"elo": elo})
            super().do_GET()

        def do_POST(self):
            m = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/move":
                MOVES.append(m["fen"])
                return self.reply({"move": rival.ask(m["fen"], 150)[0]})
            if self.path == "/eval":
                return self.reply(judge.ask(m["fen"], 60)[1])
            if self.path == "/record":
                GAMES.append(m)
                return self.reply({})
            self.send_error(404)

        def reply(self, data: dict) -> None:
            b = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass

    return http.server.ThreadingHTTPServer(("127.0.0.1", port), Page)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--elo", type=int, default=1800)
    ap.add_argument("--port", type=int, default=8710)
    o = ap.parse_args()
    print(f"http://127.0.0.1:{o.port}/")
    server(o.elo, o.port).serve_forever()
