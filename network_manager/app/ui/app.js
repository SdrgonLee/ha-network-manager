const translations = {
  en: {
    devices: "Devices", home: "Home", empty: "Register devices in the app configuration.",
    config: "Review the device list and HA host IPs in the app configuration.",
    loading: "Loading devices…", starting: "Starting browser…", connecting: "Connecting to the browser…",
    busy: "A browser session is already active. Close it or wait for it to expire.",
    unavailable: "Unable to start or connect to the browser. Check the app log.",
    expired: "The browser session has ended.", tls: "HTTPS certificate verification is disabled for this device.",
    back: "Back", forward: "Forward", refresh: "Reload", keyboard: "Keyboard",
    fullscreen: "Full screen", typing: "Remote keyboard", enter: "Enter", screen: "Remote screen",
    proxy: "Proxy Mode", browser: "Browser Mode", proxyError: "The device page could not be loaded. Try Browser Mode.",
    proxyLoading: "Loading device page…", proxyUnsupported: "This page needs Browser Mode.",
    proxyCertificate: "The device HTTPS certificate could not be verified. Check the device TLS configuration.",
    proxyNotice: "Use Proxy Mode only for trusted devices. Device scripts run in this browser.",
    warnings: "Device warnings", close: "Close",
  },
  ko: {
    devices: "장비 목록", home: "홈", empty: "App 구성에서 장비를 등록하십시오.",
    config: "App 구성의 장비 목록과 HA 호스트 IP를 확인하십시오.",
    loading: "장비 목록을 불러오는 중입니다.", starting: "브라우저를 시작하는 중입니다.",
    connecting: "브라우저에 연결하는 중입니다.",
    busy: "브라우저 세션이 사용 중입니다. 기존 세션을 종료하거나 자동 종료될 때까지 기다리십시오.",
    unavailable: "브라우저를 시작하거나 연결할 수 없습니다. App 로그를 확인하십시오.",
    expired: "브라우저 세션이 종료되었습니다.", tls: "이 장비의 HTTPS 인증서 검증이 꺼져 있습니다.",
    back: "뒤로", forward: "앞으로", refresh: "새로고침", keyboard: "키보드",
    fullscreen: "전체 화면", typing: "원격 키보드", enter: "Enter", screen: "원격 화면",
    proxy: "Proxy Mode", browser: "Browser Mode", proxyError: "장비 페이지를 불러오지 못했습니다. Browser Mode를 사용하십시오.",
    proxyLoading: "장비 페이지를 불러오는 중입니다.", proxyUnsupported: "이 페이지는 Browser Mode에서 열어야 합니다.",
    proxyCertificate: "장비의 HTTPS 인증서를 검증할 수 없습니다. 장비의 TLS 구성을 확인하십시오.",
    proxyNotice: "신뢰하는 장비에만 Proxy Mode를 사용하십시오. 장비 스크립트가 이 브라우저에서 실행됩니다.",
    warnings: "장비 경고", close: "닫기",
  },
};

const element = (id) => document.getElementById(id);
const loadRemoteViewer = () => import("./novnc/core/rfb.js").then((module) => module.default);
const list = element("list");
const viewer = element("viewer");
const screen = element("screen");
const typing = element("typing");
const keyboard = element("keyboard");
const keyboardPanel = element("keyboard-panel");
const language = element("language");
const warningDialog = element("warning-dialog");
const storageKey = `network-manager:${new URL(".", import.meta.url).pathname}`;
const languageKey = "network-manager-language";
const historyKey = "networkManagerDevice";
let devices = [];
let token = sessionStorage.getItem(storageKey);
let rfb;
let ready = false;
let pending = false;
let closing = false;
let notice;
let lastActivity = 0;
let reconnect;
let proxyViewer;
let currentDevice;
let currentViewId;

function showStatus(key) {
  notice = key;
  const status = element(viewer.hidden ? "status" : "viewer-status");
  element(viewer.hidden ? "viewer-status" : "status").hidden = true;
  status.textContent = key ? translations[language.value][key] : "";
  status.hidden = !key;
}

function setLanguage() {
  const labels = translations[language.value];
  document.documentElement.lang = language.value;
  for (const target of document.querySelectorAll("[data-label]")) {
    target.textContent = labels[target.dataset.label];
  }
  for (const target of document.querySelectorAll(".device-warning")) {
    target.setAttribute("aria-label", `${labels.warnings} · ${target.dataset.name}`);
    target.title = target.getAttribute("aria-label");
  }
  for (const target of document.querySelectorAll("[data-key], #keyboard, #fullscreen, #leave, #switch-browser")) {
    const label = labels[target.dataset.key || ({leave: "home", "switch-browser": "browser"}[target.id] ?? target.id)];
    target.title = label;
    target.setAttribute("aria-label", label);
  }
  screen.setAttribute("aria-label", labels.screen);
  showStatus(notice);
}

language.value = localStorage.getItem(languageKey)
  || (navigator.language.startsWith("ko") ? "ko" : "en");
language.addEventListener("change", () => {
  localStorage.setItem(languageKey, language.value);
  setLanguage();
});
setLanguage();

function request(path, method = "GET", body) {
  const headers = method === "GET" ? {} : { "X-Network-Manager": "1" };
  if (body) headers["Content-Type"] = "application/json";
  return fetch(new URL(`./api/${path}`, import.meta.url), {
    method, headers, cache: "no-store", body: body ? JSON.stringify(body) : undefined,
  });
}

function activity() {
  if (!token || Date.now() - lastActivity < 15000) return;
  lastActivity = Date.now();
  request(`session/${token}/activity`, "POST").catch(() => {});
}

function enterDeviceHistory() {
  const previous = history.state?.[historyKey];
  currentViewId = crypto.getRandomValues(new Uint32Array(2)).join("-");
  const entry = {id: currentViewId, page: 0, list: previous?.list ?? window.navigation?.currentEntry?.key};
  const state = {...history.state, [historyKey]: entry};
  if (previous) history.replaceState(state, "");
  else history.pushState(state, "");
}

function recordDevicePage(page) {
  const entry = history.state?.[historyKey];
  if (entry?.id !== currentViewId) return;
  history.pushState({...history.state, [historyKey]: {...entry, page}}, "");
}

async function returnToListHistory(entry) {
  if (!entry) return;
  if (entry.list) {
    try {
      await window.navigation.traverseTo(entry.list).finished;
      return;
    } catch {
      // A reload or an older WebView may have discarded the list entry.
    }
  }
  history.replaceState({...history.state, [historyKey]: null}, "");
}

function showDevices(status) {
  const entry = history.state?.[historyKey];
  currentViewId = undefined;
  const previous = rfb;
  rfb = undefined;
  ready = false;
  clearTimeout(reconnect);
  previous?.disconnect();
  proxyViewer?.close();
  proxyViewer = undefined;
  currentDevice = undefined;
  screen.replaceChildren();
  token = null;
  sessionStorage.removeItem(storageKey);
  viewer.classList.remove("expanded");
  if (document.fullscreenElement === viewer) document.exitFullscreen().catch(() => {});
  keyboardPanel.hidden = true;
  keyboard.setAttribute("aria-expanded", "false");
  typing.value = "";
  viewer.hidden = true;
  element("app").classList.remove("viewing");
  element("app-header").hidden = false;
  list.hidden = false;
  showStatus(status);
  return returnToListHistory(entry);
}

function attachScreen(RFB, pixelRatio, retried = false) {
  const currentToken = token;
  const socket = new URL(`./api/session/${currentToken}/screen`, import.meta.url);
  socket.protocol = socket.protocol === "https:" ? "wss:" : "ws:";
  const client = new RFB(screen, socket.href);
  rfb = client;
  client.qualityLevel = 9;
  client.pixelRatio = pixelRatio;
  client.focusOnClick = keyboardPanel.hidden;
  client.scaleViewport = true;
  client.resizeSession = true;
  client.addEventListener("connect", () => {
    ready = true;
    showStatus();
  });
  client.addEventListener("disconnect", () => {
    if (rfb !== client || token !== currentToken) return;
    const connected = ready;
    ready = false;
    screen.replaceChildren();
    showStatus("connecting");
    reconnect = setTimeout(async () => {
      const response = await request(`session/${currentToken}`).catch(() => null);
      if (token !== currentToken) return;
      if (response?.ok && (connected || !retried)) {
        attachScreen(RFB, pixelRatio, true);
      } else if (response?.status === 404 || response?.status === 403) {
        showDevices("expired");
      } else {
        showStatus("unavailable");
      }
    }, 650);
  });
}

async function showViewer(device, session, RFB) {
  currentDevice = device;
  enterDeviceHistory();
  const proxy = session.mode === "proxy";
  element("device-name").textContent = device.name;
  element("device-name").title = device.name;
  element("switch-browser").hidden = !proxy;
  keyboard.hidden = proxy;
  screen.classList.toggle("proxy", proxy);
  lastActivity = 0;
  list.hidden = true;
  element("app-header").hidden = true;
  element("app").classList.add("viewing");
  viewer.hidden = false;
  showStatus(proxy ? "proxyLoading" : "connecting");
  if (proxy) {
    const {openProxyViewer} = await import("./proxy-viewer.js?v=0.4.8");
    if (session.token === token && !closing) {
      proxyViewer = openProxyViewer(screen, session, showStatus, () => showDevices("expired"), recordDevicePage);
    }
  } else {
    const client = RFB || await loadRemoteViewer();
    if (session.token === token && !closing) attachScreen(client, session.pixel_ratio ?? 1);
  }
}

async function start(device, button, mode = device.mode || "browser") {
  if (pending || closing) return;
  pending = true;
  button.disabled = true;
  showStatus("starting");
  try {
    const RFB = mode === "browser" ? await loadRemoteViewer() : undefined;
    const response = await request("session", "POST", {
      device: device.id,
      mode,
      languages: navigator.languages,
      pixel_ratio: matchMedia("(pointer: coarse)").matches && devicePixelRatio >= 2 ? 2 : 1,
    });
    if (!response.ok) {
      showStatus(response.status === 409 ? "busy" : "unavailable");
      return;
    }
    const session = await response.json();
    token = session.token;
    sessionStorage.setItem(storageKey, token);
    await showViewer(device, session, RFB);
  } catch {
    if (token && !viewer.hidden) {
      await leave("unavailable");
    } else {
      showStatus("unavailable");
    }
  } finally {
    button.disabled = false;
    pending = false;
  }
}

async function load() {
  showStatus("loading");
  try {
    const response = await request("devices");
    if (!response.ok) throw new Error("Device list unavailable");
    const data = await response.json();
    devices = data.devices;
    for (const device of devices) {
      const card = document.createElement("article");
      card.className = "device-card";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "device";
      const icon = document.createElement("span");
      icon.className = `mdi ${device.icon.replace("mdi:", "mdi-")}`;
      icon.setAttribute("aria-hidden", "true");
      const name = document.createElement("span");
      name.className = "device-label";
      name.textContent = device.name;
      const mode = document.createElement("span");
      mode.className = "device-mode";
      mode.dataset.label = device.mode || "browser";
      mode.textContent = translations[language.value][mode.dataset.label];
      button.append(icon, name, mode);
      button.addEventListener("click", () => start(device, button));
      card.append(button);
      const warnings = [];
      if (device.mode === "proxy") warnings.push("proxyNotice");
      if (!device.verify_ssl) warnings.push("tls");
      if (warnings.length) {
        const warning = document.createElement("button");
        warning.type = "button";
        warning.className = "device-warning";
        warning.dataset.name = device.name;
        warning.setAttribute("aria-haspopup", "dialog");
        warning.setAttribute("aria-controls", "warning-dialog");
        const symbol = document.createElement("span");
        symbol.setAttribute("aria-hidden", "true");
        symbol.textContent = "!";
        warning.append(symbol);
        warning.addEventListener("click", () => {
          element("warning-device").textContent = device.name;
          element("warning-list").replaceChildren(...warnings.map((key) => {
            const item = document.createElement("li");
            item.dataset.label = key;
            item.textContent = translations[language.value][key];
            return item;
          }));
          warningDialog.showModal();
        });
        card.append(warning);
      }
      element("devices").append(card);
    }
    setLanguage();
    showStatus(data.config_error ? "config" : devices.length ? undefined : "empty");
    if (token) {
      const session = await request(`session/${token}`);
      if (session.ok) {
        const info = await session.json();
        const device = devices.find((item) => item.id === info.device);
        if (device) {
          await showViewer(device, {...info, token});
          return;
        }
      }
      showDevices(devices.length ? "expired" : notice);
    }
  } catch {
    showStatus("unavailable");
  }
}

async function leave(status) {
  if (!token || closing) return false;
  closing = true;
  element("leave").disabled = true;
  const response = await request(`session/${token}`, "DELETE").catch(() => null);
  const closed = response?.ok || response?.status === 404 || response?.status === 403;
  if (closed) {
    await showDevices(status);
  } else {
    showStatus("unavailable");
  }
  element("leave").disabled = false;
  closing = false;
  return closed;
}

window.addEventListener("popstate", (event) => {
  if (viewer.hidden || closing || !token) return;
  const entry = event.state?.[historyKey];
  if (entry?.id === currentViewId) {
    proxyViewer?.restore(entry.page);
  } else {
    void leave();
  }
});

element("warning-close").addEventListener("click", () => warningDialog.close());
element("leave").addEventListener("click", () => leave());
element("switch-browser").addEventListener("click", async (event) => {
  const device = currentDevice;
  const button = event.currentTarget;
  if (device && await leave()) await start(device, button, "browser");
});

const browserKeys = {
  back: ["ArrowLeft", 0xff51],
  forward: ["ArrowRight", 0xff53],
  refresh: ["F5", 0xffc2],
};
for (const button of document.querySelectorAll("[data-key]")) {
  button.addEventListener("click", () => {
    if (proxyViewer) {
      const command = button.dataset.key;
      if (command === "refresh") proxyViewer.refresh();
      if (command === "back") history.back();
      if (command === "forward" && proxyViewer.canGoForward) history.forward();
      return;
    }
    if (!ready) return;
    const [code, keysym] = browserKeys[button.dataset.key];
    if (code !== "F5") rfb.sendKey(0xffe9, "AltLeft", true);
    rfb.sendKey(keysym, code);
    if (code !== "F5") rfb.sendKey(0xffe9, "AltLeft", false);
    if (keyboardPanel.hidden) rfb.focus();
    activity();
  });
}

for (const event of ["pointerdown", "keydown", "wheel", "touchstart"]) {
  screen.addEventListener(event, activity, { capture: true, passive: true });
}
element("fullscreen").addEventListener("click", async () => {
  if (document.fullscreenElement === viewer) {
    await document.exitFullscreen();
  } else if (viewer.classList.contains("expanded")) {
    viewer.classList.remove("expanded");
  } else {
    try {
      await viewer.requestFullscreen();
    } catch {
      viewer.classList.add("expanded");
    }
  }
});

keyboard.addEventListener("click", () => {
  keyboardPanel.hidden = !keyboardPanel.hidden;
  keyboard.setAttribute("aria-expanded", String(!keyboardPanel.hidden));
  if (rfb) rfb.focusOnClick = keyboardPanel.hidden;
  if (!keyboardPanel.hidden) typing.focus({ preventScroll: true });
});
function sendText() {
  if (ready) {
    for (const character of typing.value) {
      const code = character.codePointAt(0);
      rfb.sendKey(code <= 0xff ? code : 0x01000000 + code, null);
    }
    activity();
  }
  typing.value = "";
}
typing.addEventListener("input", (event) => {
  if (!event.isComposing) sendText();
});
typing.addEventListener("compositionend", sendText);
typing.addEventListener("keydown", (event) => {
  if (ready && !event.isComposing && ["Enter", "Backspace", "Tab"].includes(event.key)) {
    if (event.key !== "Tab") event.preventDefault();
    rfb.sendKey({ Enter: 0xff0d, Backspace: 0xff08, Tab: 0xff09 }[event.key], event.code);
    activity();
  }
});
element("enter").addEventListener("click", () => {
  if (ready) rfb.sendKey(0xff0d, "Enter");
  activity();
});

load();
