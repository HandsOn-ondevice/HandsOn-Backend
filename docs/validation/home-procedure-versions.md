# 이슈 #25 · 홈과 전체 목록의 최신 승인 버전 일치

2026-11-24에 다음 환경에서 원래 프론트 시나리오를 실행했습니다.

- 프론트: HandsOn-Frontend 86e6aadea6256674b0bbda3bcfc7a10e9075f25f (이슈에서 지정한 커밋)
- 백엔드: 이 PR의 79f32b6 기반 격리 복사본
- Node: npm exec로 프로젝트 지정 24.3.0 사용
- 브라우저: Playwright Chromium, 원래 spec의 모바일 360×800 설정
- Edge: 127.0.0.1:18880, HANDSON_MODE=simulation, 별도 임시 DB
- 웹: localhost:18094, 운영 8080·GPIO·보드 DB는 사용하지 않음
- seed: kit-distance@1.0.0과 1.1.0, 1.0.0으로 시작한 preparing 세션

실행 명령(토큰은 격리 환경 기본 테스트 토큰):

```sh
HANDSON_E2E_EDGE_HOME=1 EXPO_E2E_PORT=18094 \
EXPO_PUBLIC_HANDSON_EDGE_BASE_URL=http://127.0.0.1:18880 \
HANDSON_E2E_OPERATOR_TOKEN=demo-operator-token \
HANDSON_E2E_EXPERT_TOKEN=demo-expert-token \
npm exec --yes --package=node@24.3.0 -- node node_modules/@playwright/test/cli.js test e2e/edge-home.spec.ts --workers=1
```

결과: **2 passed (25.0s)**.

1. S00 → S01 → S04: 원래 홈/전체 목록 버전 비교 단언을 변경하지 않고 통과. 새 선택은 1.1.0이며 기존 준비 세션 ID와 저장된 1.0.0을 유지합니다.
2. S00 → E01: Edge 응답의 초안·승인 절차·제출 결과 표시 통과.

추가 백엔드 검증은 tests/test_home_procedure_versions.py 및 기존 test_api.py 20개 통과입니다. 숫자 버전 비교(1.10.0 > 1.9.0), 비승인/다른 환경 제외, 새 승인 버전 추가 후에도 기존 세션 스냅샷 보존을 검증했습니다.

테스트 소스의 단언을 약화하거나 준비 세션을 새 버전으로 바꿔서 통과시키지 않았습니다. 이는 격리된 모바일 웹 검증이며 운영 보드의 진행 중인 실험을 변경하거나 취소하지 않았습니다.
