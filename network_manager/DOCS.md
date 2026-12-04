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
    verify_ssl: true
```

- `name`과 `url`은 필수입니다. `icon`의 기본값은 `mdi:lan`, `verify_ssl`의 기본값은 `true`입니다.
- RFC 1918 IPv4 및 `fd00::/8` IPv6 리터럴, HTTP/HTTPS, 사용자 지정 포트와 하위 경로를 지원합니다. IPv6 URL에서는 리터럴을 대괄호로 감쌉니다.
- 같은 장비가 다른 포트 또는 이름으로 리다이렉션하면 브라우저에서 해당 요청이 차단됩니다. 예를 들어 HTTP에서 HTTPS로 이동하는 장비는 최종 HTTPS URL을 등록합니다. 외부 스크립트, 클라우드 로그인, 외부 CAPTCHA 서버에 의존하는 장비는 일부 기능이 동작하지 않을 수 있습니다.
- HTTPS는 Chromium 인증서 검증을 사용합니다. 자체 서명 인증서나 IP가 인증서에 포함되지 않은 장비에서는 해당 장비의 `verify_ssl: false`로 예외를 지정할 수 있습니다. 이 경우 연결 대상의 신원을 인증할 수 없다는 경고를 화면에 표시합니다.

## 사용 및 세션

HA 관리자 계정으로 로그인해 **웹 UI 열기**를 선택합니다. 장비 로그인은 원격 화면에서 직접 진행합니다. 터치 기기의 키보드 버튼은 원격 화면으로 입력을 전달합니다. 장비 목록 버튼을 선택하면 현재 세션을 닫습니다.

새 세션은 접속 기기의 브라우저 언어 우선순위를 사용합니다. 언어를 바꿨다면 장비 목록으로 돌아간 뒤 다시 접속합니다. 터치를 주 입력으로 쓰는 기기에서는 원격 커서를 숨깁니다.

한 번에 한 세션을 실행합니다. 10분간 입력이 없으면 화면, Chromium, 네트워크 중계, 메모리 파일시스템의 브라우저 프로필을 정리합니다. 새 세션의 쿠키와 프로필은 새로 만듭니다. 화면 연결은 최대 2분마다 Ingress를 통해 다시 연결되며 그 시점에 권한을 다시 확인합니다. 이미 연결된 사용자 권한의 변경은 재연결 시점과 Supervisor의 권한 갱신 여부에 따라 반영됩니다.

## 접속 방식

등록한 장비는 Browser Mode에서 열립니다. 고밀도 터치 화면에는 가로·세로 최대 2배의 픽셀을 전송하므로 화면을 갱신할 때 전송량이 늘어날 수 있습니다. 앱의 키보드 버튼으로 모바일 키보드를 열면 장비 화면에서 입력칸을 바꿔도 열린 키보드를 계속 사용할 수 있습니다. 장비의 입력칸을 직접 터치해 키보드를 자동으로 여는 동작은 원격 화면이 입력 포커스 정보를 전달하지 않아 지원하지 않습니다.

Proxy Mode 검토에 참고한 `ha-local-web-ui`는 MIT 라이선스의 HA Core 통합입니다. HA WebSocket에서 세션을 발급하고, Opaque Origin 프레임에서 URL 재작성과 네트워크 요청 중계를 적용합니다. 이 App의 사용자 확인은 Supervisor Ingress를 거치며 장비 스크립트의 직접 네트워크 연결까지 차단해야 합니다. [참고 프로젝트 라이선스](https://github.com/ashald/ha-local-web-ui/blob/main/LICENSE) · [세션 발급](https://github.com/ashald/ha-local-web-ui/blob/main/custom_components/local_web_ui/websocket.py#L122) · [요청 재작성](https://github.com/ashald/ha-local-web-ui/blob/main/custom_components/local_web_ui/inject.js#L32)

로컬 Chrome 모의 페이지에서 Opaque Origin과 CSP를 적용하자 부모 DOM 접근, 직접 Fetch, 지정된 프레임 경로 밖으로의 탐색이 차단됐습니다. WebRTC 트래픽은 미등록 UDP 포트에 도달했고, 테스트한 브라우저는 CSP의 `webrtc 'block'` 지시문을 인식하지 못했습니다. 이 결과에 따라 Proxy Mode는 보류합니다. [CSP Level 3 WebRTC 통합 초안](https://w3c.github.io/webappsec-csp/#webrtc-integration)

## 보안 경계

- App은 TCP 연결의 실제 상대가 `172.30.32.2`일 때만 Supervisor가 생성한 사용자 ID와 관리자 그룹 헤더를 확인합니다. HTTP와 WebSocket에 같은 검사를 적용하고, 세션 토큰과 사용자 ID를 함께 확인합니다. Supervisor 2026.11.0부터 그룹 헤더를 지원합니다. [Supervisor Ingress 구현](https://github.com/home-assistant/supervisor/blob/2026.11.0/supervisor/api/ingress.py)
- Chromium·화면 프로세스를 별도 Linux 사용자·네트워크·PID 네임스페이스로 실행합니다. 브라우저 측 네트워크에는 루프백만 있고, Unix 소켓의 SOCKS 중계가 선택 장비 하나의 숫자 IP와 TCP 포트만 연결합니다. 따라서 하위 리소스, HTTP 리다이렉션, 장비 WebSocket도 같은 목적지 제한을 받습니다.
- Chromium의 사용자 네임스페이스 및 seccomp 샌드박스를 사용합니다. AppArmor를 강제 적용하며 Supervisor의 로컬 API 소켓을 차단합니다. 포트 매핑, 호스트 네트워크 및 별도 Linux capability를 사용하지 않습니다.

## HAOS에서 확인

운영 외부 노출 전에 설치·부팅, 관리자와 일반 사용자 접근, 두 관리자 간 세션 보호, 실제 장비의 로그인·키보드·뒤로 가기·전체 화면을 확인합니다. 관리 UI 안에서 다른 IP·포트로 이동하는 링크가 실패하는지, 세션 종료 후 다시 접속할 때 로그인 상태가 남지 않는지도 확인합니다. 브라우저 시작이 실패하면 Supervisor와 App 로그에서 AppArmor 및 사용자 네임스페이스 오류를 확인합니다.
