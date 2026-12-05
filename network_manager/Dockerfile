FROM debian:trixie-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gcc libc6-dev
COPY app/netns.c /src/netns.c
RUN gcc -std=c11 -O2 -Wall -Wextra -Werror /src/netns.c -o /netns
RUN curl --fail --silent --show-error --location https://registry.npmjs.org/@mdi/font/-/font-7.4.47.tgz -o /mdi.tgz \
    && echo "e3732d1a9779f3948dcc764f718a30bbff38573d9ada0df54ef3cc4e6f6e4e20925b36a1790c9251c4b2507ff8e9f3e7b8f416a1fdb2774a4606dcde7bf2105b  /mdi.tgz" | sha512sum -c - \
    && mkdir /mdi \
    && tar -xzf /mdi.tgz -C /mdi --strip-components=1 package/css/materialdesignicons.min.css package/fonts/materialdesignicons-webfont.woff2 package/LICENSE

FROM debian:trixie-slim
LABEL io.hass.name="HA Network Manager" \
      io.hass.description="Open registered LAN management pages from Home Assistant Ingress" \
      io.hass.type="app" \
      io.hass.arch="amd64" \
      io.hass.version="0.3.2" \
      org.opencontainers.image.licenses="MIT"
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates chromium fonts-liberation fonts-noto-cjk \
        matchbox-window-manager novnc python3-aiohttp socat tigervnc-standalone-server tini util-linux xauth \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 12000 browser \
    && useradd --system --uid 12000 --gid 12000 --home-dir /nonexistent --no-create-home browser
# Backport noVNC's nonblocking WebCodecs probe to Debian trixie.
RUN sed -i 's/^supportsWebCodecsH264Decode = await _checkWebCodecsH264DecodeSupport();$/_checkWebCodecsH264DecodeSupport().then((supported) => { supportsWebCodecsH264Decode = supported; }).catch(() => {});/' /usr/share/novnc/core/util/browser.js
# Request physical pixels from VNC while retaining CSS pixels for scaling and pointer coordinates.
RUN sed -i '/^    _requestRemoteResize() {$/,/^    }$/s/^        const size = this\._screenSize();$/        const { w, h } = this._screenSize();\n        const pixelRatio = this.pixelRatio === 2 ? 2 : 1;\n        const size = { w: w * pixelRatio, h: h * pixelRatio };/' /usr/share/novnc/core/rfb.js \
    && grep -qF 'const size = { w: w * pixelRatio, h: h * pixelRatio };' /usr/share/novnc/core/rfb.js
COPY --from=build /netns /usr/local/bin/browser-netns
COPY --from=build /mdi /opt/mdi
WORKDIR /opt/network_manager
COPY app/ .
COPY app/chromium-policy.json /etc/chromium/policies/managed/network-manager.json
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENTRYPOINT ["/usr/bin/setpriv", "--no-new-privs", "--bounding-set=-all,+chown,+dac_override,+kill,+setgid,+setuid", "--inh-caps=-all", "--ambient-caps=-all", "/usr/bin/python3", "server.py"]
