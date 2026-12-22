// Moteur d'AI OS sur l'iPhone : Python (Pyodide) + le code et les données publiés par tes PC.
import { loadPyodide } from "./pyodide/pyodide.mjs";

let R = null;
const ready = (async () => {
  const msg = await new Promise(res => { self.onmessage = e => { if (e.data.type === "init") res(e.data); }; });
  const py = await loadPyodide({ indexURL: new URL("./pyodide/", import.meta.url).href });
  await py.loadPackage(["numpy", "pandas", "python-dateutil", "pytz", "six", "tzdata"], { messageCallback: () => {} });
  const put = (p, data) => { py.FS.mkdirTree(p.slice(0, p.lastIndexOf("/")) || "/"); py.FS.writeFile(p, data); };
  for (const [path, data] of Object.entries(msg.files)) {
    if (path.startsWith("code/")) put("/app/" + path.slice(5), data);
    else if (path.startsWith("donnees/")) put("/data/" + path.slice(8), data);
    else if (path === "pea/memoire.json") put("/data/_pea_memoire.json", data);
  }
  put("/app/phone_runtime.py", new Uint8Array(await (await fetch(new URL("./phone_runtime.py", import.meta.url))).arrayBuffer()));
  py.runPython("import sys; sys.path.insert(0, '/app')");
  R = py.pyimport("phone_runtime");
  if (msg.cours) { try { R.apply_cours(JSON.stringify(msg.cours)); } catch (_) {} }   // cours relevés par le robot GitHub
  // ce qui a été fait sur l'iPhone et que le PC n'a pas encore repris : refait ici
  for (const op of msg.ops || []) {
    try { R.call("POST", op.path === "/pea/api/action" ? "/pea/api/action" : op.path, JSON.stringify(op.body), true); } catch (_) {}
  }
  try { R.call("GET", "/pea/api/state", null, true); } catch (_) {}   // prépare le suivi PEA
})();

ready.then(() => {
  self.postMessage({ type: "ready" });
  self.onmessage = e => {
    if (e.data.type === "cours") { try { R.apply_cours(JSON.stringify(e.data.data)); } catch (_) {} return; }
    const { id, method, url, body } = e.data;
    let out;
    try { out = JSON.parse(R.call(method, url, body == null ? null : (typeof body === "string" ? body : JSON.stringify(body)))); }
    catch (err) { out = { status: 500, body: { ok: false, msg: String(err), error: String(err) }, op: null }; }
    self.postMessage({ type: "res", id, out });
  };
}).catch(err => self.postMessage({ type: "error", msg: String(err && err.stack || err) }));
