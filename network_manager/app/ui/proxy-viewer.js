// A directory URL also supplies the trailing slash required by Flutter's base URI.
const frameUrl = new URL("./proxy-frame/", import.meta.url);
const relayUrl = new URL("./api/relay", import.meta.url);
const socketUrl = new URL("./api/relay/socket", import.meta.url);
socketUrl.protocol = socketUrl.protocol === "https:" ? "wss:" : "ws:";

// The iframe can navigate itself. This directory only serves the trusted bootstrap.
const framePolicy = document.createElement("meta");
framePolicy.httpEquiv = "Content-Security-Policy";
framePolicy.content = `frame-src ${frameUrl.href}`;
document.head.append(framePolicy);

const validPath = (path) => typeof path === "string" && path.length <= 4096
  && /^\/(?![\/\\])/.test(path) && !/[\r\n\\]/.test(path);
const storageLimit = 512 * 1024;

export function openProxyViewer(screen, session, showStatus, expired, recordPage) {
  let port;
  let loadTimer;
  let requests;
  let paths = [""];
  let position = 0;
  const sockets = new Map();
  const streams = new Map();
  const storage = {localStorage: [], sessionStorage: []};

  function close() {
    clearTimeout(loadTimer);
    port?.close();
    port = undefined;
    requests?.abort();
    for (const socket of sockets.values()) socket.close();
    sockets.clear();
    for (const stream of streams.values()) stream.abort();
    streams.clear();
    screen.replaceChildren();
  }

  function load(navigation) {
    close();
    const frame = document.createElement("iframe");
    frame.setAttribute("sandbox", "allow-scripts allow-forms");
    frame.title = screen.getAttribute("aria-label");
    frame.referrerPolicy = "no-referrer";
    frame.src = frameUrl.href;
    const channel = new MessageChannel();
    const current = port = channel.port1;
    const abort = requests = new AbortController();
    let relayError;
    showStatus("proxyLoading");
    loadTimer = setTimeout(() => showStatus("proxyError"), 25000);
    frame.addEventListener("load", () => {
      if (port !== current) return;
      frame.contentWindow.postMessage({type: "hanm-proxy-init", origin: session.origin, storage, ...navigation}, "*", [channel.port2]);
    }, {once: true});
    current.onmessage = async ({data}) => {
      if (port !== current || !data || typeof data !== "object") return;
      if (data.type === "ready" && validPath(data.path)) {
        clearTimeout(loadTimer);
        paths[position] = data.path;
        showStatus();
      } else if (data.type === "error" || data.type === "unsupported") {
        clearTimeout(loadTimer);
        showStatus(relayError || (data.type === "unsupported" ? "proxyUnsupported" : "proxyError"));
      } else if (data.type === "storage" && ["localStorage", "sessionStorage"].includes(data.name)) {
        const entries = data.entries;
        if (Array.isArray(entries) && entries.length <= 128 && entries.every((entry) => Array.isArray(entry)
          && entry.length === 2 && typeof entry[0] === "string" && entry[0].length <= 4096 && typeof entry[1] === "string")
          && entries.reduce((size, [key, value]) => size + key.length + value.length, 0) <= storageLimit) {
          storage[data.name] = entries;
        }
      } else if (data.type === "navigate" && validPath(data.path)) {
        paths = paths.slice(0, position + 1);
        paths.push(data.path);
        position = paths.length - 1;
        recordPage(position);
        load({path: data.path, method: data.method, headers: data.headers, body: data.body});
      } else if (data.type === "socket" && Number.isSafeInteger(data.id)) {
        const existing = sockets.get(data.id);
        const notify = (event, fields = {}) => {
          if (port === current) current.postMessage({type: "socket", id: data.id, event, ...fields});
        };
        if (data.event === "connect" && !existing && sockets.size < 4 && validPath(data.path) && Array.isArray(data.protocols)) {
          const socket = new WebSocket(socketUrl);
          sockets.set(data.id, socket);
          socket.binaryType = "arraybuffer";
          socket.onopen = () => socket.send(JSON.stringify({token: session.token, path: encodeURIComponent(data.path), protocols: data.protocols}));
          let opened = false;
          socket.onmessage = ({data: payload}) => {
            if (opened) {
              notify("message", {payload});
            } else {
              try {
                const {protocol} = JSON.parse(payload);
                opened = true;
                notify("open", {protocol});
              } catch { socket.close(); }
            }
          };
          socket.onerror = () => notify("error");
          socket.onclose = ({code, wasClean}) => {
            if (sockets.get(data.id) === socket) sockets.delete(data.id);
            notify("close", {code, wasClean});
          };
        } else if (data.event === "connect") {
          notify("error");
          notify("close", {code: 1008, wasClean: false});
        } else if (existing && data.event === "close") {
          existing.close();
        } else if (existing?.readyState === WebSocket.OPEN && data.event === "send"
          && (typeof data.payload === "string" || data.payload instanceof ArrayBuffer || data.payload instanceof Blob)) {
          existing.send(data.payload);
        }
      } else if (data.type === "events" && Number.isSafeInteger(data.id)) {
        const notify = (event, fields = {}) => {
          if (port === current) current.postMessage({type: "events", id: data.id, event, ...fields});
        };
        if (data.event === "close") {
          streams.get(data.id)?.abort();
          return;
        }
        if (data.event !== "connect" || streams.has(data.id)) return;
        if (streams.size >= 2 || data.path !== "/events") {
          notify("closed");
          return;
        }
        const stream = new AbortController();
        streams.set(data.id, stream);
        let opened = false;
        try {
          const headers = new Headers({"X-Network-Manager": "1", "X-HANM-Session": session.token,
            "X-HANM-Resource": "event-stream", "X-HANM-Path": encodeURIComponent(data.path)});
          if (typeof data.lastEventId === "string" && data.lastEventId.length <= 1024 && data.lastEventId) {
            headers.set("X-HANM-Last-Event-Id", encodeURIComponent(data.lastEventId));
          }
          const response = await fetch(relayUrl, {method: "POST", headers, signal: stream.signal,
            cache: "no-store", redirect: "error", referrerPolicy: "no-referrer"});
          if (response.status === 404 || response.status === 403) {
            if (port === current) expired();
          } else if (response.status === 204) {
            notify("closed");
          } else {
            if (!response.ok || !response.body) throw new Error();
            const reader = response.body.getReader();
            opened = true;
            notify("open");
            for (;;) {
              const {done, value} = await reader.read();
              if (done) break;
              notify("chunk", {value});
            }
            notify("retry");
          }
        } catch {
          if (!stream.signal.aborted) notify(opened ? "retry" : "error");
        } finally {
          if (streams.get(data.id) === stream) streams.delete(data.id);
        }
      } else if (data.type === "request" && Number.isSafeInteger(data.id)) {
        const reply = {type: "response", id: data.id};
        try {
          if (data.path !== null && data.path !== "" && !validPath(data.path)) throw new Error();
          const headers = new Headers({"X-Network-Manager": "1", "X-HANM-Session": session.token,
            "X-HANM-Method": data.method});
          if (data.path === null) headers.set("X-HANM-Resource", "local-font");
          else if (data.path) headers.set("X-HANM-Path", encodeURIComponent(data.path));
          for (const name of ["content-type", "accept"]) {
            if (typeof data.headers?.[name] === "string") headers.set(`X-HANM-${name}`, data.headers[name]);
          }
          const body = data.body;
          if (body != null && typeof body !== "string" && !(body instanceof ArrayBuffer)) throw new Error();
          const response = await fetch(relayUrl, {method: "POST", headers, body,
            cache: "no-store", redirect: "error", referrerPolicy: "no-referrer", signal: abort.signal});
          if (response.status === 404 || response.status === 403) {
            if (port === current) expired();
            return;
          }
          if (response.headers.get("X-HANM-Error") === "device-certificate") relayError = "proxyCertificate";
          if (!response.ok || !response.headers.has("X-HANM-Status")) throw new Error();
          reply.status = Number(response.headers.get("X-HANM-Status"));
          reply.contentType = response.headers.get("X-HANM-Content-Type") || "";
          reply.metadata = {};
          for (const name of ["devrev_set", "devtype_set", "respvaluesarr"]) {
            const value = response.headers.get(`X-HANM-${name}`);
            if (value !== null) reply.metadata[name] = value;
          }
          reply.path = decodeURIComponent(response.headers.get("X-HANM-Path") || "");
          const location = response.headers.get("X-HANM-Location");
          if (location) reply.location = decodeURIComponent(location);
          reply.body = await response.arrayBuffer();
          if (port === current) current.postMessage(reply, [reply.body]);
        } catch {
          if (port === current) current.postMessage({type: "response", id: data.id, error: true});
        }
      }
    };
    screen.append(frame);
  }

  load({path: ""});
  return {
    close,
    get canGoForward() { return position < paths.length - 1; },
    refresh() { load({path: paths[position]}); },
    restore(page) {
      if (Number.isInteger(page) && page >= 0 && page < paths.length && page !== position) {
        position = page;
        load({path: paths[position]});
      }
    },
  };
}
