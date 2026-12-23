const requests = new Map();
const sockets = new Map();
const streams = new Map();
const frameDirectory = new URL(".", location.href);
const flutterFontUrl = "https://fonts.gstatic.com/s/a/82547e25c2011910dae0116ba57d3ab9abd63f4865405677bd6f79c64487ae31.ttf";
let nextRequest = 0;
let port;
let currentPath = "/";
let deviceOrigin;
let fallbackFont;
const assets = new Map();
const storageLimit = 512 * 1024;

function send(type, data = {}) {
  port.postMessage({ type, ...data });
}

async function request(path, method = "GET", headers = {}, body) {
  const forwarded = new Headers(headers);
  let bytes;
  if (body != null) {
    const payload = new Response(body);
    if (payload.headers.has("Content-Type") && !forwarded.has("Content-Type")) {
      forwarded.set("Content-Type", payload.headers.get("Content-Type"));
    }
    bytes = await payload.arrayBuffer();
  }
  const id = ++nextRequest;
  return new Promise((resolve) => {
    requests.set(id, resolve);
    port.postMessage({type: "request", id, path, method, headers: Object.fromEntries(forwarded), body: bytes}, bytes ? [bytes] : []);
  });
}

function localPath(value, base = currentPath) {
  const origin = deviceOrigin || "https://device.invalid";
  let url = new URL(value, `${origin}${base}`);
  if (url.origin === frameDirectory.origin && !url.username && !url.password) {
    // Some device libraries expand root paths against the iframe's actual host.
    if (url.pathname.startsWith(frameDirectory.pathname)) {
      url = new URL(`./${url.pathname.slice(frameDirectory.pathname.length)}${url.search}`, `${origin}${base}`);
    } else {
      url = new URL(origin + url.pathname + url.search);
    }
  }
  if (url.origin !== origin || url.username || url.password) throw new TypeError("External device URL blocked");
  return `${url.pathname}${url.search}`;
}

function absoluteDeviceUrl(value, base = currentPath) {
  return new URL(localPath(value, base), deviceOrigin).href;
}

async function responseFor(path, method = "GET", headers, body, redirects = 0) {
  if (redirects > 10) throw new TypeError("Too many redirects");
  const response = await request(path, method, headers, body);
  if (response.error) throw new TypeError("Device request blocked");
  if (response.location) {
    const destination = localPath(response.location, response.path || path);
    if ((response.status === 303 && method !== "HEAD") || ([301, 302].includes(response.status) && method === "POST")) {
      return responseFor(destination, "GET", {}, undefined, redirects + 1);
    }
    return responseFor(destination, method, headers, body, redirects + 1);
  }
  return response;
}

function webResponse(response) {
  return new Response([204, 205, 304].includes(response.status) ? null : response.body, {
    status: response.status || 200,
    headers: response.contentType ? { "Content-Type": response.contentType } : {},
  });
}

function decodeText(response, html = false) {
  const charset = /\bcharset\s*=\s*["']?([^;"'\s>]+)/i;
  let encoding = response.contentType.match(charset)?.[1];
  if (!encoding && html) {
    const start = new TextDecoder().decode(new Uint8Array(response.body, 0, Math.min(1024, response.body.byteLength)));
    encoding = start.match(/<meta\b[^>]*\bcharset\s*=\s*["']?([^;"'\s>]+)/i)?.[1];
  }
  try { return new TextDecoder(encoding || "utf-8").decode(response.body); }
  catch { return new TextDecoder().decode(response.body); }
}

window.fetch = async (input, init = {}) => {
  const source = input instanceof Request ? input : null;
  const url = source ? source.url : input instanceof URL ? input.href : String(input);
  const method = String(init.method || source?.method || "GET").toUpperCase();
  if (method === "GET" && url === flutterFontUrl) {
    // Flutter checks the fallback font's exact length and checksum.
    const response = await (fallbackFont ??= request(null));
    if (response.error) throw new TypeError("Fallback font unavailable");
    return webResponse(response);
  }
  const path = localPath(url);
  const headers = new Headers(init.headers || source?.headers);
  const body = init.body !== undefined ? init.body : source && !["GET", "HEAD"].includes(method) ? await source.arrayBuffer() : undefined;
  const response = await responseFor(path, method, Object.fromEntries(headers), body);
  return webResponse(response);
};

class DeviceXHR extends EventTarget {
  constructor() {
    super();
    this.readyState = 0;
    this.responseType = "";
    this.response = null;
    this.responseText = "";
    this.status = 0;
    this.statusText = "";
    this.timeout = 0;
    this.withCredentials = false;
    this.upload = new EventTarget();
    this._headers = {};
    this._responseHeaders = {};
    this._method = "GET";
    this._url = "";
  }
  open(method, url, async = true) {
    if (async === false) throw new DOMException("Synchronous requests are disabled", "NotSupportedError");
    this._method = String(method).toUpperCase();
    this._url = localPath(url);
    this.readyState = 1;
    this._emit("readystatechange");
  }
  setRequestHeader(name, value) {
    this._headers[name.toLowerCase()] = value;
  }
  set onreadystatechange(callback) { this._onreadystatechange = callback; }
  get onreadystatechange() { return this._onreadystatechange; }
  set onload(callback) { this._onload = callback; }
  get onload() { return this._onload; }
  set onerror(callback) { this._onerror = callback; }
  get onerror() { return this._onerror; }
  set onloadend(callback) { this._onloadend = callback; }
  get onloadend() { return this._onloadend; }
  _emit(type) {
    const event = new Event(type);
    this.dispatchEvent(event);
    this[`on${type}`]?.call(this, event);
  }
  getResponseHeader(name) {
    const key = name.toLowerCase();
    return Object.hasOwn(this._responseHeaders, key) ? this._responseHeaders[key] || null : null;
  }
  getAllResponseHeaders() {
    return Object.entries(this._responseHeaders).map(([name, value]) => `${name}: ${value}\r\n`).join("");
  }
  abort() {}
  async send(body = null) {
    try {
      const response = await responseFor(this._url, this._method, this._headers, body ?? undefined);
      this.status = response.status || 200;
      this.statusText = "";
      this._responseHeaders = {...response.metadata};
      if (response.contentType) this._responseHeaders["content-type"] = response.contentType;
      const bytes = response.body instanceof ArrayBuffer ? response.body : new ArrayBuffer(0);
      if (this.responseType === "arraybuffer") this.response = bytes;
      else if (this.responseType === "blob") this.response = new Blob([bytes], { type: response.contentType });
      else if (this.responseType === "json") this.response = JSON.parse(new TextDecoder().decode(bytes));
      else {
        this.responseText = decodeText(response);
        this.response = this.responseType === "document" ? new DOMParser().parseFromString(this.responseText, "text/html") : this.responseText;
      }
      this.readyState = 4;
      this._emit("readystatechange");
      this._emit("load");
    } catch {
      this._emit("error");
    } finally {
      this._emit("loadend");
    }
  }
}

window.XMLHttpRequest = DeviceXHR;

class DeviceSocket extends EventTarget {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  CONNECTING = 0;
  OPEN = 1;
  CLOSING = 2;
  CLOSED = 3;
  readyState = 0;
  bufferedAmount = 0;
  binaryType = "blob";
  protocol = "";
  extensions = "";

  constructor(input, protocols = []) {
    super();
    const url = new URL(input, deviceOrigin + currentPath);
    if (url.hash) throw new DOMException("Invalid WebSocket URL", "SyntaxError");
    this.url = url.href.replace(/^http/, "ws");
    const path = localPath(url.href.replace(/^ws/, "http"));
    this.id = ++nextRequest;
    sockets.set(this.id, this);
    send("socket", {id: this.id, event: "connect", path, protocols: typeof protocols === "string" ? [protocols] : protocols});
  }

  receive(data) {
    let event;
    if (data.event === "open") {
      if (this.readyState !== this.CONNECTING) return;
      this.readyState = this.OPEN;
      this.protocol = data.protocol;
      event = new Event("open");
    } else if (data.event === "message" && this.readyState === this.OPEN) {
      const payload = data.payload instanceof ArrayBuffer && this.binaryType !== "arraybuffer" ? new Blob([data.payload]) : data.payload;
      event = new MessageEvent("message", {data: payload});
    } else if (data.event === "close") {
      this.readyState = this.CLOSED;
      sockets.delete(this.id);
      event = new CloseEvent("close", {code: data.code, wasClean: data.wasClean});
    } else if (data.event === "error") {
      event = new Event("error");
    }
    if (event) {
      this.dispatchEvent(event);
      this[`on${event.type}`]?.call(this, event);
    }
  }

  send(payload) {
    if (this.readyState === this.CONNECTING) throw new DOMException("Connection is opening", "InvalidStateError");
    if (this.readyState !== this.OPEN) return;
    if (ArrayBuffer.isView(payload)) payload = payload.buffer.slice(payload.byteOffset, payload.byteOffset + payload.byteLength);
    send("socket", {id: this.id, event: "send", payload});
  }

  close() {
    if (this.readyState >= this.CLOSING) return;
    this.readyState = this.CLOSING;
    send("socket", {id: this.id, event: "close"});
  }
}

window.WebSocket = DeviceSocket;

class DeviceEventSource extends EventTarget {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  CONNECTING = 0;
  OPEN = 1;
  CLOSED = 2;
  readyState = 0;
  retry = 3000;
  lastEventId = "";

  constructor(input, options = {}) {
    super();
    this.path = localPath(input);
    this.url = new URL(this.path, deviceOrigin).href;
    this.withCredentials = Boolean(options.withCredentials);
    this.id = ++nextRequest;
    streams.set(this.id, this);
    this.connect();
  }

  connect() {
    this.decoder = new TextDecoder();
    this.buffer = "";
    this.eventName = "";
    this.eventData = "";
    send("events", {id: this.id, event: "connect", path: this.path, lastEventId: this.lastEventId});
  }

  emit(event) {
    this.dispatchEvent(event);
    const callback = this[`on${event.type}`];
    if (typeof callback === "function") callback.call(this, event);
  }

  receive({event, value}) {
    if (event === "open") {
      this.readyState = this.OPEN;
      this.emit(new Event("open"));
    } else if (event === "chunk") {
      this.read(value);
    } else if (event === "closed") {
      this.close();
      this.emit(new Event("error"));
    } else {
      if (event === "retry") this.read(undefined, true);
      if (this.readyState === this.CLOSED) return;
      this.readyState = this.CONNECTING;
      this.timer = setTimeout(() => this.connect(), this.retry);
      if (event === "error") this.emit(new Event("error"));
    }
  }

  read(chunk, final = false) {
    if (final && !this.buffer.endsWith("\r")) return;
    const text = this.buffer + this.decoder.decode(chunk, {stream: !final}) + (final ? "\n" : "");
    const newline = /\r\n|\r(?!$)|\n/g;
    let start = 0;
    for (const match of text.matchAll(newline)) {
      const line = text.slice(start, match.index);
      start = match.index + match[0].length;
      if (!line) {
        const name = this.eventName || "message";
        const data = this.eventData;
        this.eventData = this.eventName = "";
        if (data) this.emit(new MessageEvent(name, {data: data.slice(0, -1), lastEventId: this.lastEventId, origin: deviceOrigin}));
        if (this.readyState === this.CLOSED) return;
        continue;
      }
      const colon = line.indexOf(":");
      const field = colon < 0 ? line : line.slice(0, colon);
      const value = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
      if (field === "data") this.eventData += `${value}\n`;
      else if (field === "event") this.eventName = value;
      else if (field === "id" && value.length <= 1024 && !/[\x00-\x1f\x7f\u0100-\uffff]/.test(value)) this.lastEventId = value;
      else if (field === "retry" && /^\d+$/.test(value)) this.retry = Math.min(60000, Math.max(1000, Number(value)));
      if (this.eventData.length > 1048576) break;
    }
    this.buffer = text.slice(start);
    if (this.buffer.length > 1048576 || this.eventData.length > 1048576) {
      this.close();
      this.emit(new Event("error"));
    }
  }

  close() {
    if (this.readyState === this.CLOSED) return;
    this.readyState = this.CLOSED;
    clearTimeout(this.timer);
    streams.delete(this.id);
    send("events", {id: this.id, event: "close"});
  }
}

window.EventSource = DeviceEventSource;

// New windows cannot use the opaque-origin relay, so same-origin popups
// navigate the current device frame instead.
window.open = (input) => {
  if (!port || !deviceOrigin || input === undefined || input === null || input === "") return null;
  let path;
  try {
    path = localPath(String(input));
  } catch {
    return null;
  }
  send("navigate", { path });
  return { closed: false, focus() {}, blur() {}, postMessage() {}, close() { this.closed = true; } };
};

// Opaque-origin documents cannot access the real cookie store. Keep page
// cookies in memory instead of throwing while the device scripts initialize.
const cookies = new Map();
Object.defineProperty(document, "cookie", {
  configurable: true,
  get() {
    return [...cookies].map(([name, value]) => `${name}=${value}`).join("; ");
  },
  set(value) {
    const [pair, ...attributes] = String(value).split(";");
    // SMLIGHT writes this UI marker before checking whether its login is enabled.
    if (/^SLZB_UI=1(?:;|$)/.test(value)) return;
    const separator = pair.indexOf("=");
    if (separator < 1) return;
    const name = pair.slice(0, separator).trim();
    const cookieValue = pair.slice(separator + 1).trim();
    if (!name || name.length > 256 || cookieValue.length > 4096) return;
    const expired = attributes.some((attribute) => {
      const [key, ...rest] = attribute.trim().split("=");
      const setting = rest.join("=").trim();
      if (key.toLowerCase() === "max-age") return Number(setting) <= 0;
      if (key.toLowerCase() === "expires") {
        const time = Date.parse(setting);
        return Number.isFinite(time) && time <= Date.now();
      }
      return false;
    });
    if (expired) {
      cookies.delete(name);
    } else if (cookies.has(name) || cookies.size < 64) {
      cookies.delete(name);
      cookies.set(name, cookieValue);
    }
  },
});

function revokeAssets() {
  for (const value of assets.values()) URL.revokeObjectURL(value);
  assets.clear();
}

function hasPageContent() {
  return [...document.body.childNodes].some((node) => {
    if (node.nodeType === Node.TEXT_NODE) return !!node.textContent.trim();
    if (!(node instanceof Element) || node.matches("script,style,link,template,noscript")) return false;
    return node.getBoundingClientRect().height > 0;
  });
}

function singleFrameSource(parsed) {
  const frames = [...parsed.querySelectorAll("iframe[src], frame[src]")];
  if (frames.length !== 1) return null;
  const clone = parsed.body?.cloneNode(true);
  if (!clone) return null;
  clone.querySelectorAll("iframe, frame, script, style, link, meta, template, noscript").forEach((node) => node.remove());
  if (clone.textContent.trim() || clone.querySelector("img, svg, canvas, video, audio, object, embed, input, button, select, textarea")) return null;
  return frames[0].getAttribute("src")?.trim() || null;
}

async function asset(value, base, kind) {
  if (/^(?:data:|blob:)/i.test(value)) return value;
  const path = localPath(value, base);
  const key = `${kind}:${path}`;
  if (assets.has(key)) return assets.get(key);
  const response = await responseFor(path);
  if (response.status < 200 || response.status >= 300) throw new TypeError("Device resource unavailable");
  const blob = new Blob([response.body], { type: response.contentType || "application/octet-stream" });
  const url = URL.createObjectURL(blob);
  assets.set(key, url);
  return url;
}

async function prepareModules(scripts, base) {
  const entries = new Map();
  const modules = scripts.filter((script) => script.type.toLowerCase() === "module");
  if (!modules.length) return entries;
  const lexer = createModuleLexer();
  await lexer.init;
  const graph = new Map();
  let size = 0;

  async function visit(path, inline) {
    if (graph.has(path)) return;
    if (graph.size >= 64) throw new TypeError("Too many device modules");
    graph.set(path, null);
    try {
      let source = inline;
      let resourcePath = path;
      if (source === undefined) {
        const response = await responseFor(path);
        if (response.status < 200 || response.status >= 300) throw new TypeError("Device module unavailable");
        resourcePath = response.path || path;
        source = decodeText(response);
      }
      size += source.length;
      if (size > 16 * 1024 * 1024) throw new TypeError("Device module graph too large");
      const [imports] = lexer.parse(source);
      for (const item of imports.reverse()) {
        if (!item.n) continue;
        try {
          if (!/^(?:\/|\.{1,2}\/|https?:)/i.test(item.n)) throw new TypeError("Unsupported module specifier");
          const dependency = localPath(item.n, resourcePath);
          await visit(dependency);
          const from = item.d < 0 ? item.s - 1 : item.s;
          const to = item.d < 0 ? item.e + 1 : item.e;
          source = source.slice(0, from) + JSON.stringify(new URL(dependency, deviceOrigin).href) + source.slice(to);
        } catch (error) {
          if (item.d < 0) throw error;
        }
      }
      const url = URL.createObjectURL(new Blob([source], {type: "text/javascript"}));
      assets.set(`module:${path}`, url);
      graph.set(path, url);
    } catch (error) {
      graph.delete(path);
      throw error;
    }
  }

  for (const [index, script] of modules.entries()) {
    const path = script.hasAttribute("src") ? localPath(script.getAttribute("src"), base) : `${base}#proxy-module-${index}`;
    await visit(path, script.hasAttribute("src") ? undefined : script.textContent);
    entries.set(script, graph.get(path));
  }
  const map = document.createElement("script");
  map.type = "importmap";
  map.textContent = JSON.stringify({imports: Object.fromEntries([...graph].map(([path, url]) => [new URL(path, deviceOrigin).href, url]))});
  document.head.append(map);
  return entries;
}

// Script loaders can append their element before the upstream resource has arrived.
const scriptSource = Object.getOwnPropertyDescriptor(HTMLScriptElement.prototype, "src");
const scriptLoads = new WeakMap();
Object.defineProperty(HTMLScriptElement.prototype, "src", {
  ...scriptSource,
  get() { return scriptLoads.get(this)?.source ?? scriptSource.get.call(this); },
  set(value) {
    const source = String(value);
    scriptLoads.delete(this);
    if (!deviceOrigin || !source || source.startsWith("blob:")) {
      scriptSource.set.call(this, value);
      return;
    }
    let original;
    try {
      original = absoluteDeviceUrl(source);
    } catch {
      const load = {};
      scriptLoads.set(this, load);
      Promise.resolve().then(() => {
        if (scriptLoads.get(this) !== load) return;
        scriptLoads.delete(this);
        this.dispatchEvent(new Event("error"));
      });
      return;
    }
    const load = {source: original};
    scriptLoads.set(this, load);
    asset(source, currentPath, "script").then((url) => {
      if (scriptLoads.get(this) !== load) return;
      scriptSource.set.call(this, url);
    }).catch(() => {
      if (scriptLoads.get(this) !== load) return;
      scriptLoads.delete(this);
      this.dispatchEvent(new Event("error"));
    });
  },
});
const nativeSetAttribute = Element.prototype.setAttribute;
HTMLScriptElement.prototype.setAttribute = function (name, value) {
  if (String(name).toLowerCase() === "src") {
    this.src = value;
    return;
  }
  return nativeSetAttribute.call(this, name, value);
};

const imageSource = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
const inputSource = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "src");
const imageLoads = new WeakMap();
function setImageSource(element, value) {
  if (element instanceof HTMLInputElement) inputSource.set.call(element, value);
  else imageSource.set.call(element, value);
}
function relayImageSource(image, value) {
  const source = String(value);
  imageLoads.delete(image);
  if (!deviceOrigin || !port || !source) {
    setImageSource(image, value);
    return;
  }
  if (/^(?:blob|data):/i.test(source)) {
    setImageSource(image, value);
    return;
  }
  let original;
  try {
    original = absoluteDeviceUrl(source);
  } catch {
    return;
  }
  const load = {source: original, pending: true};
  imageLoads.set(image, load);
  asset(source, currentPath, "IMG").then((url) => {
    if (imageLoads.get(image) !== load) return;
    load.pending = false;
    setImageSource(image, url);
  }).catch(() => {
    if (imageLoads.get(image) === load) imageLoads.delete(image);
  });
}
Object.defineProperty(HTMLImageElement.prototype, "src", {
  ...imageSource,
  set(value) { relayImageSource(this, value); },
});
Object.defineProperty(HTMLInputElement.prototype, "src", {
  ...inputSource,
  set(value) {
    if (this.type === "image") relayImageSource(this, value);
    else inputSource.set.call(this, value);
  },
});
HTMLImageElement.prototype.setAttribute = function (name, value) {
  const key = String(name).toLowerCase();
  if (key === "src") {
    relayImageSource(this, value);
    return;
  }
  if (key === "srcset") {
    if (!this.hasAttribute("src")) {
      const candidate = String(value).split(",")[0].trim().split(/\s+/)[0];
      if (candidate) relayImageSource(this, candidate);
    }
    return;
  }
  return nativeSetAttribute.call(this, name, value);
};
HTMLInputElement.prototype.setAttribute = function (name, value) {
  const key = String(name).toLowerCase();
  if (key === "src" && this.type === "image") {
    relayImageSource(this, value);
    return;
  }
  if (key === "type") {
    nativeSetAttribute.call(this, name, value);
    if (this.type === "image" && this.hasAttribute("src")) {
      const current = this.getAttribute("src");
      if (current && !/^(?:blob|data):/i.test(current)) relayImageSource(this, current);
    }
    return;
  }
  return nativeSetAttribute.call(this, name, value);
};
function relayImage(image) {
  if (!deviceOrigin || !port) return;
  const src = image.getAttribute("src");
  const srcset = image.getAttribute("srcset");
  if (srcset) image.removeAttribute("srcset");
  let candidate = src;
  if (!candidate && srcset) candidate = srcset.split(",")[0].trim().split(/\s+/)[0];
  if (!candidate || /^(?:blob|data):/i.test(candidate)) return;
  let original;
  try {
    original = absoluteDeviceUrl(candidate);
  } catch {
    return;
  }
  if (imageLoads.get(image)?.source === original) return;
  relayImageSource(image, candidate);
}

async function rewriteCss(css, base) {
  const urls = [...css.matchAll(/url\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*))\s*\)/gi)];
  let result = css;
  for (const match of urls) {
    const original = match[1] ?? match[2] ?? match[3].trim();
    if (!original || original.startsWith("#")) continue;
    try {
      const rewritten = await asset(original, base, "css");
      result = result.replace(match[0], `url("${rewritten}")`);
    } catch {
      result = result.replace(match[0], 'url("")');
    }
  }
  return result;
}

const styleTextLoads = new WeakMap();
const styleAttributeLoads = new WeakMap();
const stylesheetLinks = new WeakSet();
function relayStyleElement(style) {
  if (!deviceOrigin || !port) return;
  const text = style.textContent;
  if (!text || !/url\(/i.test(text)) return;
  const base = style.dataset.hanmStylesheet || currentPath;
  if (styleTextLoads.get(style)?.text === text) return;
  const load = {text};
  styleTextLoads.set(style, load);
  rewriteCss(text, base).then((rewritten) => {
    if (styleTextLoads.get(style) !== load) return;
    if (rewritten !== text && style.textContent === text) style.textContent = rewritten;
    styleTextLoads.delete(style);
  }).catch(() => {
    if (styleTextLoads.get(style) === load) styleTextLoads.delete(style);
  });
}
function relayStyleAttribute(element) {
  if (!deviceOrigin || !port || !element.hasAttribute("style")) return;
  const text = element.getAttribute("style");
  if (!text || !/url\(/i.test(text)) return;
  if (styleAttributeLoads.get(element)?.text === text) return;
  const load = {text};
  styleAttributeLoads.set(element, load);
  rewriteCss(text, currentPath).then((rewritten) => {
    if (styleAttributeLoads.get(element) !== load) return;
    if (rewritten !== text && element.getAttribute("style") === text) {
      nativeSetAttribute.call(element, "style", rewritten);
    }
    styleAttributeLoads.delete(element);
  }).catch(() => {
    if (styleAttributeLoads.get(element) === load) styleAttributeLoads.delete(element);
  });
}
function relayStylesheetLink(link) {
  if (!deviceOrigin || !port || stylesheetLinks.has(link)) return;
  const href = link.getAttribute("href");
  if (!href) return;
  stylesheetLinks.add(link);
  (async () => {
    const path = localPath(href, currentPath);
    const response = await responseFor(path);
    if (response.status < 200 || response.status >= 300) return;
    const style = document.createElement("style");
    if (link.media) style.media = link.media;
    style.dataset.hanmStylesheet = response.path || path;
    style.textContent = await rewriteCss(decodeText(response), style.dataset.hanmStylesheet);
    link.replaceWith(style);
  })().catch(() => {});
}
function isImageElement(element) {
  return element instanceof HTMLImageElement
    || (element instanceof HTMLInputElement && element.type === "image");
}
function processDynamicNode(node) {
  if (!deviceOrigin || !port || !node || node.nodeType !== Node.ELEMENT_NODE) return;
  const visit = (element) => {
    if (isImageElement(element)) relayImage(element);
    else if (element instanceof HTMLStyleElement) relayStyleElement(element);
    else if (element instanceof HTMLLinkElement && /\bstylesheet\b/i.test(element.rel)) relayStylesheetLink(element);
    if (element.hasAttribute("style")) relayStyleAttribute(element);
  };
  visit(node);
  for (const element of node.querySelectorAll("img, input[type=image], style, link, [style]")) visit(element);
}
let resourceObserver;
function startResourceObserver() {
  resourceObserver?.disconnect();
  resourceObserver = new MutationObserver((mutations) => {
    if (!deviceOrigin || !port) return;
    for (const mutation of mutations) {
      if (mutation.type === "attributes") {
        const target = mutation.target;
        if (mutation.attributeName === "src" && isImageElement(target)) {
          const src = target.getAttribute("src");
          if (src && !/^(?:blob|data):/i.test(src)) relayImage(target);
        } else if (mutation.attributeName === "srcset" && target instanceof HTMLImageElement) {
          if (target.hasAttribute("srcset")) relayImage(target);
        } else if (mutation.attributeName === "type" && target instanceof HTMLInputElement) {
          if (target.type === "image" && target.hasAttribute("src")) relayImage(target);
        } else if (mutation.attributeName === "style") {
          relayStyleAttribute(target);
        }
      } else if (mutation.type === "childList") {
        if (mutation.target instanceof HTMLStyleElement) relayStyleElement(mutation.target);
        for (const node of mutation.addedNodes) processDynamicNode(node);
      }
    }
  });
  resourceObserver.observe(document, {
    childList: true, subtree: true, attributes: true,
    attributeFilter: ["src", "srcset", "type", "style"],
  });
}

// Flutter loads fonts through FontFace rather than through a stylesheet.
window.FontFace = new Proxy(window.FontFace, {
  construct(NativeFontFace, [family, source, descriptors]) {
    if (typeof source !== "string" || !/url\(/i.test(source)) {
      return new NativeFontFace(family, source, descriptors);
    }
    const face = new NativeFontFace(family, 'local("__ProxyFont__")', descriptors);
    let loading;
    const load = () => loading ??= rewriteCss(source, currentPath).then((rewritten) =>
      new NativeFontFace(family, rewritten, descriptors).load());
    Object.defineProperties(face, {
      load: {value: load},
      loaded: {get: load},
    });
    return face;
  },
});

async function loadResource(node, base) {
  for (const attr of ["src", "poster"]) {
    if (node.hasAttribute(attr)) {
      try { node.setAttribute(attr, await asset(node.getAttribute(attr), base, node.tagName)); }
      catch { node.removeAttribute(attr); }
    }
  }
  if (node.hasAttribute("srcset")) node.removeAttribute("srcset");
  if (node.hasAttribute("style")) node.setAttribute("style", await rewriteCss(node.getAttribute("style"), base));
}

async function render(path, method = "GET", headers = {}, body, refreshes = 0) {
  if (refreshes > 10) throw new TypeError("Too many page redirects");
  revokeAssets();
  const response = await responseFor(path, method, headers, body);
  const type = (response.contentType || "").toLowerCase();
  if (!type.includes("text/html") && !type.includes("application/xhtml+xml")) {
    const blob = new Blob([response.body], { type: response.contentType || "application/octet-stream" });
    document.body.replaceChildren();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "";
    link.textContent = "Download";
    document.body.append(link);
    send("ready", { path: response.path || path, title: document.title });
    return;
  }

  const html = decodeText(response, true);
  const parsed = new DOMParser().parseFromString(html, "text/html");
  const baseElement = parsed.querySelector("base[href]");
  let base = response.path || path;
  try { if (baseElement) base = localPath(baseElement.getAttribute("href"), base); } catch {}
  const refresh = parsed.querySelector('meta[http-equiv="refresh" i]')?.content;
  const redirect = refresh?.match(/^\s*0(?:\.0+)?\s*;\s*url\s*=\s*(.*?)\s*$/i)?.[1];
  // Older device entry pages can consist of a single literal location assignment.
  const scriptRedirect = html.match(/^\s*<script\b[^>]*>\s*(?:(?:window|top|self)\.)?location(?:\.href)?\s*=\s*(["'])([^"'\\]+)\1\s*;?\s*<\/script>\s*$/i)?.[2];
  if (redirect || scriptRedirect) {
    const destination = (redirect || scriptRedirect).replace(/^(["'])(.*)\1$/, "$2");
    return render(localPath(destination, base), "GET", {}, undefined, refreshes + 1);
  }
  if (parsed.body?.tagName === "FRAMESET") {
    const source = singleFrameSource(parsed);
    if (source !== null) {
      try {
        return render(localPath(source, base), "GET", {}, undefined, refreshes + 1);
      } catch {}
    }
    send("unsupported");
    return;
  }
  const frameSource = singleFrameSource(parsed);
  if (frameSource !== null) {
    try {
      return render(localPath(frameSource, base), "GET", {}, undefined, refreshes + 1);
    } catch {}
  }
  parsed.querySelectorAll("base, meta[http-equiv], iframe, frame, object, embed").forEach((node) => node.remove());

  for (const node of parsed.querySelectorAll("link[rel~='stylesheet']")) {
    try {
      const sheet = await responseFor(localPath(node.getAttribute("href"), base));
      const style = parsed.createElement("style");
      style.textContent = decodeText(sheet);
      style.media = node.media;
      style.dataset.hanmStylesheet = sheet.path || base;
      node.replaceWith(style);
    } catch { node.remove(); }
  }
  for (const node of parsed.querySelectorAll("style")) {
    node.textContent = await rewriteCss(node.textContent, node.dataset.hanmStylesheet || base);
    delete node.dataset.hanmStylesheet;
  }
  for (const node of parsed.querySelectorAll("img, input[type=image], video, audio, source, track, embed")) await loadResource(node, base);
  for (const node of parsed.querySelectorAll("[style]")) await loadResource(node, base);

  document.title = parsed.title;
  document.documentElement.replaceWith(document.importNode(parsed.documentElement, true));
  currentPath = base;
  startResourceObserver();
  const scripts = [...document.querySelectorAll("script")];
  const modules = await prepareModules(scripts, base);
  for (const oldScript of scripts) {
    const type = oldScript.getAttribute("type")?.toLowerCase();
    if (type && !["module", "text/javascript", "application/javascript", "application/ecmascript", "text/ecmascript"].includes(type)) continue;
    const script = document.createElement("script");
    for (const attribute of oldScript.attributes) {
      if (attribute.name !== "src" && attribute.name !== "integrity" && attribute.name !== "nonce") script.setAttribute(attribute.name, attribute.value);
    }
    if (type === "module" || oldScript.hasAttribute("src")) {
      try {
        const sourceValue = oldScript.getAttribute("src");
        const source = modules.get(oldScript) || await asset(sourceValue, base, "script");
        script.async = false;
        if (sourceValue !== null) {
          let original;
          try {
            original = absoluteDeviceUrl(sourceValue, base);
          } catch {}
          if (original) scriptLoads.set(script, {source: original});
          scriptSource.set.call(script, source);
        } else {
          script.src = source;
        }
        // LuCI discovers its module directory from the original script element.
        oldScript.type = "application/x-device-script";
        oldScript.removeAttribute("id");
        await new Promise((resolve, reject) => { script.onload = resolve; script.onerror = reject; oldScript.after(script); });
      } catch (error) {
        oldScript.remove();
        if (type === "module") throw error;
      }
    } else {
      script.textContent = oldScript.textContent;
      oldScript.replaceWith(script);
    }
  }

  document.addEventListener("click", navigateLink);
  document.addEventListener("submit", submitForm);
  document.dispatchEvent(new Event("DOMContentLoaded", {bubbles: true}));
  window.dispatchEvent(new Event("load"));
  const ready = () => send("ready", { path: response.path || path, title: document.title });
  if (hasPageContent()) {
    ready();
  } else {
    const observer = new MutationObserver(() => {
      if (!hasPageContent()) return;
      clearTimeout(timeout);
      observer.disconnect();
      ready();
    });
    const timeout = setTimeout(() => {
      observer.disconnect();
      if (hasPageContent()) ready();
      else send("unsupported");
    }, 5000);
    observer.observe(document.body, {childList: true, subtree: true, attributes: true, characterData: true});
  }
}

function navigateLink(event) {
  const anchor = event.target.closest?.("a[href], area[href]");
  if (!anchor || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const href = anchor.getAttribute("href");
  if (href.startsWith("#")) return;
  event.preventDefault();
  try { send("navigate", {path: localPath(href)}); } catch {}
}

async function submitForm(event) {
  const form = event.target;
  if (!(form instanceof HTMLFormElement) || event.defaultPrevented) return;
  event.preventDefault();
  await navigateForm(form, event.submitter);
}

async function navigateForm(form, button) {
  try {
    const method = (button?.getAttribute("formmethod") || form.method || "GET").toUpperCase();
    const path = localPath(button?.getAttribute("formaction") || form.getAttribute("action") || currentPath);
    const fields = new FormData(form, button ?? undefined);
    if (method === "GET") {
      send("navigate", {path: `${path.split("?")[0]}?${new URLSearchParams(fields)}`});
    } else {
      const encoding = button?.getAttribute("formenctype") || form.enctype;
      const payload = new Response(encoding === "multipart/form-data" ? fields : new URLSearchParams(fields));
      const body = await payload.arrayBuffer();
      port.postMessage({type: "navigate", path, method, headers: {"content-type": payload.headers.get("Content-Type")}, body}, [body]);
    }
  } catch { send("error"); }
}

HTMLFormElement.prototype.submit = function () { void navigateForm(this); };

function installStorage(name, entries) {
  const values = new Map(entries);
  const save = () => send("storage", {name, entries: [...values]});
  const api = {
    get length() { return values.size; },
    key: (index) => [...values.keys()][index] ?? null,
    getItem: (key) => values.get(String(key)) ?? null,
    setItem(key, value) {
      key = String(key);
      value = String(value);
      let size = key.length + value.length;
      for (const [existingKey, existingValue] of values) {
        if (existingKey !== key) size += existingKey.length + existingValue.length;
      }
      if (key.length > 4096 || size > storageLimit || (!values.has(key) && values.size === 128)) {
        throw new DOMException("Storage quota exceeded", "QuotaExceededError");
      }
      values.set(key, value);
      save();
    },
    removeItem(key) { values.delete(String(key)); save(); },
    clear() { values.clear(); save(); },
  };
  Object.defineProperty(window, name, {value: new Proxy(api, {
    get: (target, key) => key in target ? target[key] : values.get(key),
    set(target, key, value) { target.setItem(key, value); return true; },
    deleteProperty(target, key) { target.removeItem(key); return true; },
  })});
}

addEventListener("message", (event) => {
  if (event.source !== parent || event.data?.type !== "hanm-proxy-init" || !event.ports[0] || port) return;
  port = event.ports[0];
  try {
    deviceOrigin = new URL(event.data.origin).origin;
  } catch {
    send("error");
    return;
  }
  port.onmessage = ({ data }) => {
    if (data?.type === "socket") sockets.get(data.id)?.receive(data);
    if (data?.type === "events") streams.get(data.id)?.receive(data);
    if (data?.type === "response") {
      const pending = requests.get(data.id);
      if (!pending) return;
      requests.delete(data.id);
      pending(data);
    }
  };
  port.start();
  for (const name of ["localStorage", "sessionStorage"]) installStorage(name, event.data.storage[name]);
  render(event.data.path ?? "", event.data.method || "GET", event.data.headers || {}, event.data.body)
    .catch(() => send("error"));
});
