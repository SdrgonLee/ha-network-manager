# HA Network Manager

Home Assistant OS amd64에서 등록한 LAN 장비의 웹 관리 페이지를 여는 App입니다. App 내부의 Chromium이 장비 웹페이지를 처리하고 Home Assistant Ingress는 원격 화면과 입력을 전달합니다.

## 설치

1. Home Assistant OS와 Supervisor를 최신 버전으로 업데이트합니다. Supervisor 2026.11.0 이상과 AppArmor가 필요합니다.
2. [릴리스](https://github.com/SdrgonLee/ha-network-manager/releases)에서 소스를 다운로드합니다. 압축을 풀고 `network_manager` 폴더를 HA의 `/local_apps`에 복사합니다. 구버전 설치에서는 같은 공유 폴더가 `/addons`로 표시될 수 있습니다.
3. **설정 → 앱 → 앱 스토어**를 새로고침하고 **Local apps → HA Network Manager → 설치**를 선택합니다. Supervisor가 이미지를 빌드하며, 이때 Debian 패키지와 고정 버전 MDI 패키지 다운로드가 필요합니다.
4. **구성**에 장비와 HA 호스트 IP를 입력한 뒤 App을 시작합니다. **웹 UI 열기**에서 장비를 선택합니다. 구성을 바꾼 후 App을 재시작합니다.

Supervisor가 익명으로 읽을 수 있는 GitHub 저장소에서는 **앱 스토어 → 메뉴 → 저장소**에 저장소 URL을 추가해 설치할 수 있습니다. 이 프로젝트의 GitHub 저장소는 비공개이므로 소스 다운로드 후 로컬 App으로 설치합니다. [Home Assistant 로컬 App 안내](https://contributors.home-assistant.io/apps/first-app/)

[장비 구성과 초기 검증 절차](network_manager/DOCS.md)

## 개발

```sh
docker buildx build --load --platform linux/amd64 -t ha-network-manager:0.1.0 network_manager
python -m pip install 'aiohttp>=3.11,<4' pyyaml
python -m unittest discover -s tests -v
```

MIT 라이선스. Docker 이미지에 사용하는 [Material Design Icons](https://pictogrammers.com/library/mdi/) 웹폰트에는 Apache-2.0이 적용됩니다.
