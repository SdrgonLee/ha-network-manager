# HA Network Manager

## 장비 등록

App의 **구성**에서 `ha_host_ips`에 HA 호스트의 모든 내부 IP를 입력합니다. HA Core나 다른 HA 시스템 API를 가리키는 내부 프록시에도 해당하는 IP를 추가합니다. App은 호스트 IP를 자동 조회하지 않으며, 장비를 등록할 때 이 목록이 필요합니다. 입력한 주소의 모든 포트와 Supervisor 전용 네트워크를 차단합니다.

아래 주소는 예시입니다. `url`에 로그인 정보나 토큰을 추가하지 마십시오.

```yaml
ha_host_ips:
  - 192.168.90.10
devices:
  - name: 메인 공유기
    url: http://192.168.90.1
    icon: mdi:router-wireless
  - name: NAS
    url: https://192.168.90.20:5001/manage/
    icon: mdi:nas
    mode: proxy
    verify_ssl: true
```

- `name`과 `url`은 필수입니다. `icon`의 기본값은 `mdi:lan`, `verify_ssl`의 기본값은 `true`입니다.
- `mode`는 `browser` 또는 `proxy`입니다. 생략하면 Browser Mode를 사용합니다. Proxy Mode는 신뢰하는 장비에만 지정합니다.
- RFC 1918 IPv4 및 `fd00::/8` IPv6 리터럴, HTTP/HTTPS, 사용자 지정 포트와 하위 경로를 지원합니다. IPv6 URL에서는 리터럴을 대괄호로 감쌉니다.
- 같은 장비가 다른 포트 또는 이름으로 리다이렉션하면 브라우저에서 해당 요청이 차단됩니다. 예를 들어 HTTP에서 HTTPS로 이동하는 장비는 최종 HTTPS URL을 등록합니다. 외부 스크립트, 클라우드 로그인, 외부 CAPTCHA 서버에 의존하는 장비는 일부 기능이 동작하지 않을 수 있습니다.
- HTTPS는 Chromium 인증서 검증을 사용합니다. 자체 서명 인증서나 IP가 인증서에 포함되지 않은 장비에서는 해당 장비의 `verify_ssl: false`로 예외를 지정할 수 있습니다. 이 경우 연결 대상의 신원을 인증할 수 없다는 경고를 화면에 표시합니다.
- Proxy Mode에서 자체 서명 HTTPS 인증서를 사용하려면, 장비에서 확인한 인증서의 DER SHA-256 지문을 `proxy_cert_sha256`에 16진수 64자로 지정할 수 있습니다. HTTP와 WebSocket 모두 지정된 인증서만 허용합니다. 이 설정은 Proxy Mode에만 적용되며 `verify_ssl: true`와 함께 사용합니다. 장비 인증서를 교체하면 새 지문을 확인한 뒤 설정을 갱신합니다.

## 사용 및 세션

HA 관리자 계정으로 로그인해 **웹 UI 열기**를 선택합니다. 장비 로그인은 원격 화면에서 직접 진행합니다. 터치 기기의 키보드 버튼은 원격 화면으로 입력을 전달합니다. 상단 툴바의 홈 버튼을 선택하면 현재 세션을 닫고 장비 목록으로 돌아갑니다.

새 세션은 접속 기기의 브라우저 언어 우선순위를 사용합니다. 언어를 바꿨다면 장비 목록으로 돌아간 뒤 다시 접속합니다. 터치를 주 입력으로 쓰는 기기에서는 원격 커서를 숨깁니다.

한 번에 한 세션을 실행합니다. 10분간 입력이 없으면 화면, Chromium, 네트워크 중계, 메모리 파일시스템의 브라우저 프로필을 정리합니다. 새 세션의 쿠키와 프로필은 새로 만듭니다. 화면 연결은 최대 2분마다 Ingress를 통해 다시 연결되며 그 시점에 권한을 다시 확인합니다. 이미 연결된 사용자 권한의 변경은 재연결 시점과 Supervisor의 권한 갱신 여부에 따라 반영됩니다.

## 접속 방식

**Browser Mode**에서는 격리된 Chromium이 화면을 전송합니다. 고밀도 터치 화면에는 가로·세로 최대 2배의 픽셀을 전송합니다. 모바일에서 장비 입력칸을 선택한 뒤 App의 키보드 버튼으로 키보드를 엽니다. 장비가 여는 새 창은 격리된 Chromium 화면 안에서 열리며 등록한 IP·포트 제한을 그대로 받습니다.

**Proxy Mode**에서는 접속 기기의 브라우저가 장비 페이지와 입력 필드를 렌더링합니다. Chromium과 VNC는 실행하지 않습니다. 장비 구성에서 `mode: proxy`를 지정하고 App을 다시 시작한 뒤 접속합니다. 페이지 호환성에 문제가 있으면 장비 화면 상단의 모니터 버튼으로 **Browser Mode**를 선택합니다. 이 선택은 현재 접속에만 적용됩니다.

Android 뒤로가기는 Proxy Mode에서 장비의 이전 페이지로 이동합니다. 장비의 첫 페이지와 Browser Mode에서는 장비 목록으로 돌아갑니다. Browser Mode에서 원격 페이지를 뒤로 이동하려면 화면 상단의 뒤로 버튼을 사용합니다. Proxy Mode 또는 인증서 검증 예외의 안내는 장비 목록에 있는 해당 카드의 느낌표를 누르면 표시합니다.

같은 등록 Origin의 즉시 HTML 자동 이동, 단독 스크립트로 선언된 주소 이동, 일반 폼, 같은 등록 Origin을 향하는 `window.open()` 새 창 요청, 단일 iframe/frame 래퍼, 고전 JavaScript와 실행 중 추가되는 스크립트 청크, 실행 중 추가·변경되는 이미지·이미지 입력(`<input type="image">`)과 스타일·스타일시트의 배경·폰트·아이콘 리소스, CSS, Fetch, 비동기 XHR, WebSocket과 서버 `Set-Cookie` 로그인으로 동작합니다. `window.open()`은 현재 장비 화면의 페이지 이동으로 처리하며, App의 뒤로가기로 이전 페이지에 돌아갑니다. 새로고침은 현재 장비 페이지를 GET으로 다시 요청합니다. 로그인 쿠키는 App 메모리에 저장하며, 페이지 저장소와 페이지 스크립트의 `document.cookie`는 현재 문서 메모리에서 모사합니다. 장비의 실제 쿠키는 스크립트에 노출하지 않습니다. 프록시는 10분간 요청이 없거나 시작 후 30분이 지나면 종료합니다. HTTP 요청·응답은 각각 최대 16 MiB입니다. 장비로 보내는 HTTP 요청은 최대 8개까지 동시에 처리하며, 초과 요청은 최대 15초까지 대기한 뒤 처리합니다.

검증한 ipTIME Flutter 버전에서 요청하는 Noto Sans KR은 App 이미지에 포함된 동일한 파일로 제공합니다. App은 이 글꼴을 외부 CDN에서 내려받지 않습니다. [글꼴 라이선스](app/assets/noto-sans-kr-OFL.txt)

같은 장비의 ES 모듈은 정적 가져오기와 문자열 리터럴 `import()`를 지원합니다. 모듈 주소 분석에 [es-module-lexer 1.7.0 (MIT)](app/assets/es-module-lexer-LICENSE.txt)을 포함합니다. `EventSource`는 등록 장비의 `/events` 경로만 중계합니다. SMLIGHT 관리 화면의 상태 값은 장비 응답 헤더 `respValuesArr`를 검증해 전달합니다.

Proxy Mode는 Ingress 화면의 밝은 모드와 어두운 모드 설정을 장비 화면의 `prefers-color-scheme`에 전달합니다. SMLIGHT처럼 자체 테마 설정을 사용하는 장비는 장비 화면에서 테마를 선택합니다.

HTTP Basic·Digest 인증 팝업, JavaScript의 `document.cookie`로만 발급하는 로그인, 동기 XHR, 실행 중 계산되는 모듈 주소, 중첩 프레임, `about:blank` 문서를 직접 채우거나 `window.opener`로 통신하는 팝업, 스크립트의 `location` 변경 및 동적으로 삽입되는 일부 리소스는 Browser Mode가 필요할 수 있습니다. SMLIGHT 자체 로그인이 켜져 있으면 Browser Mode를 사용합니다. SMLIGHT에서 외부 서버가 제공하는 언어를 선택했으면 펌웨어가 내장 영어로 표시할 수 있으며, 별도 SVG 파일을 참조하는 아이콘은 일부 보이지 않을 수 있습니다. 장비와 펌웨어별 호환성은 실제 화면에서 확인합니다.

## 보안 경계

- App은 TCP 연결의 실제 상대가 `172.30.32.2`일 때만 Supervisor가 생성한 사용자 ID와 관리자 그룹 헤더를 확인합니다. HTTP와 WebSocket에 같은 검사를 적용하고, 세션 토큰과 사용자 ID를 함께 확인합니다. Supervisor 2026.11.0부터 그룹 헤더를 지원합니다. [Supervisor Ingress 구현](https://github.com/home-assistant/supervisor/blob/2026.11.0/supervisor/api/ingress.py)
- Chromium·화면 프로세스를 별도 Linux 사용자·네트워크·PID 네임스페이스로 실행합니다. 브라우저 측 네트워크에는 루프백만 있고, Unix 소켓의 SOCKS 중계가 선택 장비 하나의 숫자 IP와 TCP 포트만 연결합니다. 따라서 하위 리소스, HTTP 리다이렉션, 장비 WebSocket과 장비가 연 새 창도 같은 목적지 제한을 받습니다.
- Chromium의 사용자 네임스페이스 및 seccomp 샌드박스를 사용합니다. AppArmor를 강제 적용하며 Supervisor의 로컬 API 소켓을 차단합니다. 포트 매핑, 호스트 네트워크 및 별도 Linux capability를 사용하지 않습니다.
- Proxy Mode는 Opaque Origin 프레임에서 장비 코드를 실행합니다. 프레임 전용 CSP를 HTTP 응답에도 적용하고, 상위 화면이 제한된 메시지 채널을 통해 인증된 요청을 중계합니다. HA 쿠키와 인증 헤더는 장비에 전달하지 않습니다. HTTP, WebSocket, 이벤트 스트림과 `window.open()` 페이지 이동은 등록 장비의 동일 IP·포트로 제한합니다. WebSocket과 이벤트 스트림의 리다이렉션은 차단합니다. [참고 프로젝트와 라이선스](https://github.com/ashald/ha-local-web-ui/blob/main/LICENSE)
- Proxy Mode에서는 장비 스크립트가 관리자 기기에서 실행됩니다. 모의 Chrome 격리 검증에서 부모 DOM과 직접 Fetch 접근은 차단됐지만, WebRTC 트래픽은 미등록 UDP 포트에 도달했습니다. App의 목적지 검사는 App이 중계하는 연결에 적용됩니다. 관리자 기기에서 출발하는 통신까지 제한해야 하는 장비에는 Browser Mode를 사용합니다. [CSP Level 3 WebRTC 통합 초안](https://w3c.github.io/webappsec-csp/#webrtc-integration)

## HAOS에서 확인

운영 외부 노출 전에 설치·부팅, 관리자와 일반 사용자 접근, 두 관리자 간 세션 보호, 실제 장비의 로그인·키보드·뒤로 가기·전체 화면을 확인합니다. 관리 UI 안에서 다른 IP·포트로 이동하는 링크가 실패하는지, 장비가 새 창을 여는 기능(ipTIME Easy Mesh 관리툴 등)이 동작하는지, 세션 종료 후 다시 접속할 때 로그인 상태가 남지 않는지도 확인합니다. 브라우저 시작이 실패하면 Supervisor와 App 로그에서 AppArmor 및 사용자 네임스페이스 오류를 확인합니다.
