# HA Network Manager

Home Assistant OS amd64에서 등록한 LAN 장비의 웹 관리 페이지를 Supervisor Ingress로 여는 App입니다.

Browser Mode가 기본입니다. 신뢰하는 장비에 `mode: proxy`를 지정하면 기기에서 장비 화면을 직접 렌더링합니다. [Proxy Mode 사용법과 보안 범위](network_manager/DOCS.md#접속-방식)

## 설치

1. Home Assistant OS와 Supervisor를 최신 버전으로 업데이트합니다. Supervisor 2026.11.0 이상과 AppArmor가 필요합니다.
2. **설정 → 앱 → 앱 설치 → ⋮ → 저장소**에서 `https://github.com/SdrgonLee/ha-network-manager`를 추가합니다.
3. 앱 스토어에서 **HA Network Manager → 설치**를 선택합니다. Supervisor가 GitHub Container Registry의 `ghcr.io/sdrgonlee/ha-network-manager`에서 릴리스 버전에 맞는 amd64 이미지를 내려받습니다. 기기에서 직접 빌드하지 않으며, 설치는 GitHub Container Registry에 접근 가능한 네트워크에서 진행합니다.
4. **구성**에 장비와 HA 호스트 IP를 입력한 뒤 App을 시작합니다. **웹 UI 열기**에서 장비를 선택합니다. 구성을 바꾼 후 App을 재시작합니다.

로컬 App으로 설치하려면 릴리스에서 소스를 내려받고, 압축을 푼 `network_manager` 폴더를 HA의 `/local_apps`에 복사한 뒤 앱 스토어의 **Local apps**에서 설치합니다. [릴리스](https://github.com/SdrgonLee/ha-network-manager/releases) · [Home Assistant 로컬 App 안내](https://contributors.home-assistant.io/apps/first-app/)

[장비 구성과 초기 검증 절차](network_manager/DOCS.md)

## 개발

앱 이미지와 같은 Python 3.13 및 aiohttp 3.11 계열에서 테스트합니다.

```sh
docker buildx build --load --platform linux/amd64 -t ha-network-manager:dev network_manager
python -m pip install 'aiohttp==3.11.16' pyyaml
python -m unittest discover -s tests -v
```

MIT 라이선스. Docker 이미지에 사용하는 [Material Design Icons](https://pictogrammers.com/library/mdi/) 웹폰트에는 Apache-2.0이 적용됩니다.
