const DB_NAME = "pdf-viewer";
const DB_VER = 1;
const STORE = "handoff";

function openDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VER);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE);
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function tx(db, mode) {
  return db.transaction(STORE, mode).objectStore(STORE);
}

export async function putHandoff(bytes, name) {
  const db = await openDb();
  const key = "h" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  await new Promise((resolve, reject) => {
    const req = tx(db, "readwrite").put({ bytes, name, at: Date.now() }, key);
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error);
  });
  db.close();

  prune().catch(() => {});
  return key;
}

export async function takeHandoff(key) {
  const db = await openDb();
  const rec = await new Promise((resolve, reject) => {
    const req = tx(db, "readonly").get(key);
    req.onsuccess = () => resolve(req.result || null);
    req.onerror = () => reject(req.error);
  });
  if (rec) {
    await new Promise((resolve) => {
      const req = tx(db, "readwrite").delete(key);
      req.onsuccess = () => resolve();
      req.onerror = () => resolve();
    });
  }
  db.close();
  return rec;
}

async function prune() {
  const db = await openDb();
  const store = tx(db, "readwrite");
  const cutoff = Date.now() - 2 * 3600 * 1000;
  await new Promise((resolve) => {
    const req = store.openCursor();
    req.onsuccess = () => {
      const cur = req.result;
      if (!cur) return resolve();
      if (!cur.value || (cur.value.at || 0) < cutoff) cur.delete();
      cur.continue();
    };
    req.onerror = () => resolve();
  });
  db.close();
}
