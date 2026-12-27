#!/usr/bin/env python3
"""A worker that tries to persist a CryptoKey must stay responsive.

Adapted from Search 23501545 for the NordPass popup freeze. Run
`./build.sh debug` then `python3 Tests/extension_worker_cryptokey.py`.
The probe uses a temporary copy of the app and a local MV3 extension.
Set SEARCH_NORDPASS=1 to also check the store build in that profile.
"""
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import split_view as sv  # noqa: E402

sv.use("extension-worker-cryptokey")
BUNDLE = "com.officecommun.search.cryptokey." + secrets.token_hex(5)
NORDPASS = "eiaeiblijfjekdanodkjadfinkhbfgcd"
work = Path(tempfile.mkdtemp(prefix="search-cryptokey-"))
NAME = "KeyStore"

FILES = {
    "manifest.json": json.dumps({"manifest_version": 3, "name": NAME, "version": "1.0",
                                 "background": {"service_worker": "bg.js"}}),
    "bg.js": """
const database = new Promise((resolve, reject) => {
  const request = indexedDB.open("keys", 1);
  request.onupgradeneeded = () => request.result.createObjectStore("k");
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});

async function write(method) {
  const key = method === "plain" ? null :
    await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt"]);
  const db = await database;
  const tx = db.transaction("k", "readwrite");
  const store = tx.objectStore("k");
  if (method === "plain") {
    const record = { plain: [1, "two", new Uint8Array(3)] };
    record.self = record;
    store.put(record, "v");
  } else if (method === "put") {
    store.put({ nested: [key] }, "v");
  } else if (method === "add") {
    store.add(new Map([[key, true]]), "another");
  } else if (method === "update") {
    await new Promise((resolve, reject) => {
      const request = store.openCursor();
      request.onsuccess = () => {
        try { request.result.update(new Set([key])); resolve(); }
        catch (error) { reject(error); }
      };
      request.onerror = () => reject(request.error);
    });
  }
  await new Promise((resolve, reject) => {
    tx.oncomplete = resolve;
    tx.onabort = () => reject(tx.error);
  });
  return "stored";
}
chrome.runtime.onMessage.addListener((method, sender, reply) => {
  write(method).then(reply, error => reply(error.name));
  return true;
});
""",
    "page.html": "<!doctype html><title>KeyStore</title>",
}


def probe_copy():
    app = work / "Search.app"
    shutil.copytree(Path(sv.ROOT, "build", "Search.app"), app, symlinks=True)
    subprocess.run(["/usr/libexec/PlistBuddy", "-c", f"Set :CFBundleIdentifier {BUNDLE}", str(app / "Contents/Info.plist")], check=True)
    (app / "Contents/embedded.provisionprofile").unlink(missing_ok=True)
    subprocess.run(["codesign", "-f", "-s", "-", "--entitlements", str(Path(sv.ROOT, "Search.entitlements")), "--deep", str(app)],
                   check=True, capture_output=True)
    return str(app)


def nordpass(t):
    """The real one from the store (needs the network): its background is a
    page, and starts. Nobody signs in."""
    sv.cmd({"do": "ext-add", "id": NORDPASS, "yes": True})
    ext = None
    for _ in range(180):
        ext = next((x for x in sv.cmd({"do": "extensions"})["extensions"] if x["id"] == NORDPASS and x["loaded"]), None)
        if ext: break
        time.sleep(0.5)
    t.ok("NordPass installs from the Chrome Web Store and loads", ext is not None)
    if not ext: return
    time.sleep(8)
    found = list(Path(sv.SUPPORT).rglob(f"{NORDPASS}/manifest.json"))
    background = json.loads(found[0].read_text())["background"] if found else {}
    t.ok("its background is run as a page", "js/background.js" in background.get("scripts", []), background)
    # Its consent page, which its background opens after an install: the
    # popup waits on that one, drawing nothing to read.
    asked = None
    for _ in range(40):
        asked = next((x for x in sv.sp("state")["tabs"] if x["url"].startswith(f"chrome-extension://{NORDPASS}/app.html")), None)
        if asked: break
        time.sleep(0.5)
    t.ok("its background opens its first page", asked is not None)
    if not asked: return
    tab = asked["id"]
    page = sv.ev(tab, "(() => { const b = chrome.extension.getBackgroundPage && chrome.extension.getBackgroundPage(); return b ? typeof b.document : 'none'; })()")
    t.ok("its background is there, with a document", page == "object", page)

    # Only this probe's own new database and throwaway key. Reopening the
    # same extension is enough to check persistence without a user account.
    def storage_check(tab_id, write):
        script = """
        window.testResult = 'waiting';
        (async () => {
          const b = chrome.extension.getBackgroundPage();
          const result = req => new Promise((ok, fail) => {
            req.onsuccess = () => ok(req.result);
            req.onerror = () => fail(req.error);
          });
          const opening = b.indexedDB.open('quo-storage-test', 1);
          opening.onupgradeneeded = () => opening.result.createObjectStore('keys');
          const db = await result(opening);
          try {
            if (WRITE) {
              const key = await b.crypto.subtle.generateKey({name:'AES-GCM',length:128},false,['encrypt']);
              await result(db.transaction('keys','readwrite').objectStore('keys').put(key,'probe'));
            }
            const key = await result(db.transaction('keys').objectStore('keys').get('probe'));
            return key && key.type === 'secret' && !key.extractable ? 'stored' : 'missing';
          } finally { db.close(); }
        })().then(v => window.testResult = v, e => window.testResult = String(e)); true
        """
        sv.ev(tab_id, script.replace('WRITE', json.dumps(write)))
        for _ in range(40):
            result = sv.ev(tab_id, "window.testResult")
            if result != 'waiting': return result
            time.sleep(0.25)
        return 'timeout'

    result = storage_check(tab, True)
    t.ok("NordPass background can store a non-exportable test key", result == "stored", result)
    if result != "stored": return
    sv.quit()
    sv.launch()
    for _ in range(60):
        if any(x["id"] == NORDPASS and x["loaded"] for x in sv.cmd({"do": "extensions"})["extensions"]): break
        time.sleep(0.5)
    tab = sv.cmd({"do": "ext-page", "id": NORDPASS, "path": "app.html"})["id"]
    sv.cmd({"do": "wait", "id": tab, "seconds": 10})
    time.sleep(1)
    result = storage_check(tab, False)
    t.ok("the same key is available after a browser restart", result == "stored", result)


def main():
    t = sv.T()
    folder = work / "ext"
    folder.mkdir()
    for name, body in FILES.items(): (folder / name).write_text(body)
    sv.APP = probe_copy()
    try:
        sv.setup(sidebar=True)
        sv.launch()
        sv.cmd({"do": "ext-answer", "answer": "yes"})
        sv.cmd({"do": "ext-folder", "path": str(folder), "yes": True})
        ext = None
        for _ in range(60):
            ext = next((x for x in sv.cmd({"do": "extensions"})["extensions"] if x["name"] == NAME and x["loaded"]), None)
            if ext: break
            time.sleep(0.5)
        t.ok("the extension loads", ext is not None)
        if not ext: return t
        tab = sv.cmd({"do": "ext-page", "id": ext["id"], "path": "page.html"})["id"]
        time.sleep(1.5)

        def ask(what):
            sv.ev(tab, f"window.R = 'waiting'; setTimeout(() => chrome.runtime.sendMessage({json.dumps(what)}, v => {{ window.R = String(v); }}), 50); 1")
            for _ in range(20):
                time.sleep(0.5)
                try: r = sv.ev(tab, "window.R")
                except RuntimeError as e: return f"page stopped answering: {e}"
                if r != "waiting": return r
            return "waiting"
        t.ok("plain values are stored", ask("plain") == "stored")
        for method in ("put", "add", "update"):
            result = ask(method)
            t.ok(f"{method} refuses a nested CryptoKey", result == "DataCloneError", result)
            if result != "DataCloneError": return t
        t.ok("the page still runs script", sv.ev(tab, "document.title") == NAME)
        t.ok("and the worker still answers", ask("plain") == "stored")
        if os.environ.get("SEARCH_NORDPASS") == "1":
            nordpass(t)
    finally:
        sv.finish()
        for kind in ("WebKit", "Caches", "HTTPStorages"):
            shutil.rmtree(Path.home() / "Library" / kind / BUNDLE, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)
    return t


if __name__ == "__main__":
    result = main()
    result.done()
    sys.exit(1 if result.failed else 0)
