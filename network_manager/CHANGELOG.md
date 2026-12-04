# Changelog

## 0.1.2

- Debian의 aiohttp 3.11에 없는 `RequestKey` 사용을 제거해 앱 시작 오류를 수정했습니다.

## 0.1.1

- Dockerfile의 두 단계를 Debian으로 지정해 Supervisor가 전달하는 기본 이미지 인수로 실행 단계가 Alpine으로 바뀌는 설치 오류를 수정했습니다.

## 0.1.0

- 장비 구성, 한국어·영어 원격 화면, 기록 탐색과 전체 화면.
- 관리자 전용 Ingress, 선택 장비 IP·포트 연결 제한, 장비별 TLS 검증.
- 단일 임시 Chromium 세션, 10분 유휴 만료, 프로세스와 프로필 자동 정리.
