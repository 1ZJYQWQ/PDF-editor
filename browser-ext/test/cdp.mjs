// 最小 CDP 客户端：启动 Chrome → 连 WebSocket → 执行一段 JS → 打印结果。
//
// 为什么不引 puppeteer/playwright：本机没有，也不想为一次验证装 200MB。
// CDP 的 WebSocket 帧很简单（客户端掩码 + 文本帧），够用就行。
//
// 用法：
//   node cdp.mjs <url> "<js 表达式>" [截图.png] [超时毫秒]

import { spawn } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import net from "node:net";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const CHROME = process.env.CHROME ||
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";

const [url, expr, shot, timeoutArg] = process.argv.slice(2);
if (!url || !expr) {
  console.error("用法: node cdp.mjs <url> \"<js>\" [shot.png] [timeoutMs]");
  process.exit(2);
}
const timeout = Number(timeoutArg || 30000);

const userDir = fs.mkdtempSync(path.join(os.tmpdir(), "cdp_"));
// 按换行切：路径里常有空格，按空格切会把 --load-extension=C://a b\ext 切碎
const extra = (process.env.CHROME_ARGS || "").split("\n").filter(Boolean);
const chrome = spawn(CHROME, [
  "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
  "--no-first-run", "--no-default-browser-check",
  "--remote-debugging-port=0", `--user-data-dir=${userDir}`,
  "--window-size=1200,900", ...extra, "about:blank",
], { stdio: ["ignore", "pipe", "pipe"] });

let buf = "";
const wsUrl = await new Promise((resolve, reject) => {
  const to = setTimeout(() => reject(new Error("Chrome 没给出调试地址")), 20000);
  chrome.stderr.on("data", (d) => {
    buf += d.toString();
    const m = buf.match(/DevTools listening on (ws:\/\/\S+)/);
    if (m) { clearTimeout(to); resolve(m[1]); }
  });
});

// ---- 极简 WebSocket 客户端 ----
const u = new URL(wsUrl);
const sock = net.connect(Number(u.port), u.hostname);
const key = randomBytes(16).toString("base64");
await new Promise((res, rej) => {
  sock.once("connect", () => {
    sock.write(
      `GET ${u.pathname} HTTP/1.1\r\nHost: ${u.host}\r\n` +
      `Upgrade: websocket\r\nConnection: Upgrade\r\n` +
      `Sec-WebSocket-Key: ${key}\r\nSec-WebSocket-Version: 13\r\n\r\n`);
  });
  let head = "";
  const onData = (d) => {
    head += d.toString("latin1");
    if (head.includes("\r\n\r\n")) {
      sock.off("data", onData);
      const ok = /HTTP\/1\.1 101/.test(head);
      ok ? res() : rej(new Error("握手失败: " + head.split("\r\n")[0]));
    }
  };
  sock.on("data", onData);
});

let pending = Buffer.alloc(0);
const waiters = new Map();
const events = [];

function readFrames(chunk) {
  pending = Buffer.concat([pending, chunk]);
  while (pending.length >= 2) {
    const fin = (pending[0] & 0x80) !== 0;
    const op = pending[0] & 0x0f;
    let len = pending[1] & 0x7f;
    let off = 2;
    if (len === 126) { len = pending.readUInt16BE(2); off = 4; }
    else if (len === 127) { len = Number(pending.readBigUInt64BE(2)); off = 10; }
    if (pending.length < off + len) return;
    const payload = pending.subarray(off, off + len);
    pending = pending.subarray(off + len);
    if (op === 0x1 && fin) {
      let msg;
      try { msg = JSON.parse(payload.toString("utf8")); } catch { continue; }
      if (msg.id && waiters.has(msg.id)) {
        waiters.get(msg.id)(msg);
        waiters.delete(msg.id);
      } else if (msg.method) {
        events.push(msg);
      }
    }
    // 分片/ping 不处理：CDP 的消息都很小，不会分片
  }
}
sock.on("data", readFrames);

let nextId = 1;
function send(method, params = {}, sessionId) {
  const id = nextId++;
  const msg = { id, method, params };
  if (sessionId) msg.sessionId = sessionId;
  const data = Buffer.from(JSON.stringify(msg));
  const mask = randomBytes(4);
  const head = data.length < 126
    ? Buffer.from([0x81, 0x80 | data.length])
    : Buffer.from([0x81, 0x80 | 126, data.length >> 8, data.length & 255]);
  const masked = Buffer.alloc(data.length);
  for (let i = 0; i < data.length; i++) masked[i] = data[i] ^ mask[i % 4];
  sock.write(Buffer.concat([head, mask, masked]));
  return new Promise((res) => waiters.set(id, res));
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

try {
  if (process.env.CDP_VERBOSE) {
    console.error("--- chrome stderr ---");
    console.error(buf.split("\n").filter((l) =>
      /ext|manifest|Extension|ERROR/i.test(l)).slice(-15).join("\n"));
  }
  if (process.env.CDP_TARGETS) {
    const { result: ts } = await send("Target.getTargets", {});
    console.error(JSON.stringify(
      (ts.targetInfos || []).map((x) => x.type + " " + x.url.slice(0, 60))));
  }
  // 先开空白页，attach 之后再导航 —— 直接 createTarget(url) 会在导航完成前
  // 就拿到一个 about:blank 的执行上下文，量到的全是空值（踩过）。
  const { result: t } = await send("Target.createTarget", { url: "about:blank" });
  const { result: a } = await send("Target.attachToTarget",
    { targetId: t.targetId, flatten: true });
  const sid = a.sessionId;
  await send("Page.enable", {}, sid);
  await send("Runtime.enable", {}, sid);
  await send("Log.enable", {}, sid);
  await send("Network.enable", {}, sid);

  const loaded = new Promise((res) => {
    const timer = setInterval(() => {
      if (events.some((e) => e.method === "Page.loadEventFired")) {
        clearInterval(timer);
        res(true);
      }
    }, 100);
    setTimeout(() => { clearInterval(timer); res(false); }, 20000);
  });
  await send("Page.navigate", { url }, sid);
  await loaded;

  // 等就绪：引用方给的表达式里可以带 __ready 判断
  const deadline = Date.now() + timeout;
  let value = null, lastErr = null;
  while (Date.now() < deadline) {
    const r = await send("Runtime.evaluate", {
      expression: expr, awaitPromise: true, returnByValue: true,
    }, sid);
    if (r.result?.exceptionDetails) {
      lastErr = r.result.exceptionDetails.text + " " +
        (r.result.exceptionDetails.exception?.description || "");
    } else {
      value = r.result?.result?.value;
      if (value !== "PENDING") break;
    }
    await sleep(250);
  }

  if (shot) {
    const s = await send("Page.captureScreenshot", { format: "png" }, sid);
    if (s.result?.data) fs.writeFileSync(shot, Buffer.from(s.result.data, "base64"));
  }

  console.log(JSON.stringify({
    ok: lastErr == null,
    value,
    error: lastErr,
    events: events
      .filter((e) => /exceptionThrown|entryAdded|loadingFailed/.test(e.method))
      .slice(-12)
      .map((e) => {
        const p = e.params || {};
        return {
          m: e.method,
          text: p.entry?.text || p.exceptionDetails?.exception?.description ||
            p.exceptionDetails?.text || p.errorText || "",
          url: p.entry?.url || p.blockedReason || "",
        };
      }),
  }, null, 1));
} catch (e) {
  console.log(JSON.stringify({ ok: false, error: String(e && e.stack || e) }));
} finally {
  try { chrome.kill(); } catch {}
}
