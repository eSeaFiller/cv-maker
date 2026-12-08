#!/usr/bin/env python3
"""Import regression for CV Maker.

Serves the repo on 127.0.0.1, opens tests/import/run.html in headless Chrome,
and waits for the page to POST its results back. Nothing leaves this machine:
the app is opened with #cvtest, which turns telemetry off.

  python3 tests/import/run.py                      # synthetic fixtures (text-layer PDFs)
  python3 tests/import/run.py --ocr ../ocr         # also the image fixtures (tesseract assets dir)
  python3 tests/import/run.py --private ~/cv-tests # a folder of your own resumes (never commit it)
  python3 tests/import/run.py --update             # accept the current output as expected

A fixture folder holds manifest.json ([{"file": "a.pdf"}, {"file": "a.png", "ocr": true, "loose": true, "like": "a.pdf"}])
and expected/<file>.json, which --update writes. "loose" checks only the shape (OCR output varies a
little between engine builds), "like" compares with another fixture's expected file, and "warn"
reports differences without failing the run (a known-hard image).
"""
import argparse, http.server, json, os, shutil, subprocess, sys, tempfile, threading, time, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
           "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "google-chrome", "chromium", "chromium-browser"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--private", help="folder with your own manifest.json + expected/ (served at /private/)")
    ap.add_argument("--ocr", help="folder with tesseract.js assets (tesseract.min.js, worker.min.js, core/, lang/)")
    ap.add_argument("--app", default="cv-maker.html", help="built file to test, relative to the repo (default cv-maker.html)")
    ap.add_argument("--chrome", help="path to Chrome / Chromium")
    ap.add_argument("--update", action="store_true", help="write current results into expected/")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--show", action="store_true", help="print the extracted text of failing fixtures")
    ap.add_argument("--dump", help="write every fixture's extracted text into this folder (<file>.txt)")
    a = ap.parse_args()

    mounts = {"/private/": a.private and os.path.abspath(os.path.expanduser(a.private)),
              "/ocr/": a.ocr and os.path.abspath(os.path.expanduser(a.ocr))}
    got = {}
    done = threading.Event()

    class H(http.server.SimpleHTTPRequestHandler):
        def translate_path(self, path):
            p = urllib.parse.unquote(urllib.parse.urlsplit(path).path)
            for prefix, root in mounts.items():
                if root and p.startswith(prefix):
                    full = os.path.normpath(os.path.join(root, p[len(prefix):]))
                    return full if full.startswith(root) else root
            full = os.path.normpath(os.path.join(REPO, p.lstrip("/")))
            return full if full.startswith(REPO) else REPO

        def do_POST(self):
            if self.path != "/result":
                self.send_error(404); return
            n = int(self.headers.get("Content-Length", 0))
            got["results"] = json.loads(self.rfile.read(n) or b"[]")
            self.send_response(204); self.end_headers()
            done.set()

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    chrome = a.chrome or next((c for c in CHROMES if shutil.which(c) or os.path.exists(c)), None)
    if not chrome:
        sys.exit("Chrome not found; pass --chrome")

    suites = [("fixtures", "fixtures/")]
    if mounts["/private/"]:
        suites.append(("private", "/private/"))
    failed = 0
    for name, d in suites:
        q = {"dir": d, "report": "1", "app": "../../" + a.app}
        if mounts["/ocr/"]:
            q["ocr"] = "/ocr/"
        url = "http://127.0.0.1:%d/tests/import/run.html?%s" % (port, urllib.parse.urlencode(q))
        prof = tempfile.mkdtemp(prefix="cvtest-")
        got.clear(); done.clear()
        p = subprocess.Popen([chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                              "--user-data-dir=" + prof, url],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        ok = done.wait(a.timeout)
        p.terminate()
        try: p.wait(10)
        except subprocess.TimeoutExpired: p.kill()
        shutil.rmtree(prof, ignore_errors=True)
        if not ok:
            print("[%s] timed out after %ds" % (name, a.timeout)); failed += 1; continue
        root = mounts["/private/"] if name == "private" else os.path.join(HERE, "fixtures")
        print("[%s] %.0fs" % (name, time.time() - t0))
        for r in got["results"]:
            st = r.get("status")
            print("  %-6s %s%s" % (st, r["file"], "  (%d ms)" % r["ms"] if r.get("ms") else ""))
            for line in (r.get("diff") or [])[:12]:
                print("         " + line)
            if st == "fail":
                failed += 1
                if a.show and r.get("text"):
                    print("\n".join("         | " + t for t in r["text"].splitlines()[:25]))
            if a.dump and r.get("text") is not None:
                os.makedirs(a.dump, exist_ok=True)
                with open(os.path.join(a.dump, r["file"] + ".txt"), "w", encoding="utf-8") as f:
                    f.write(r["text"])
            like = {f["file"]: f.get("like") for f in json.load(open(os.path.join(root, "manifest.json"), encoding="utf-8"))}
            if a.update and like.get(r["file"]):
                pass   # checked against another fixture's expected file; nothing of its own to write
            elif a.update and r.get("actual") is not None and st in ("new", "fail", "pass"):
                os.makedirs(os.path.join(root, "expected"), exist_ok=True)
                with open(os.path.join(root, "expected", r["file"] + ".json"), "w", encoding="utf-8") as f:
                    json.dump(r["actual"], f, ensure_ascii=False, indent=1)
                    f.write("\n")
    srv.shutdown()
    if a.update:
        print("expected/ updated")
    sys.exit(1 if failed and not a.update else 0)


if __name__ == "__main__":
    main()
