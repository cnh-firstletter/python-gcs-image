# python-gcs-image

Cloud Storage에 저장된 이미지의 서빙 URL을 발급하는 Flask 서비스다.
App Engine Standard의 Python 3.14 런타임에서 실행된다.
이 서비스는 URL을 JSON으로 반환하고 Google 이미지 서빙 인프라가 실제 이미지 요청을 처리한다.

## API

```http
GET /image-url?bucket=example.invalid&image=fixtures%2Fportrait.jpg
```

- `bucket`에는 `gs://`를 제외한 버킷 이름을 넣는다.
- `image`에는 버킷 안의 객체 이름을 넣는다. 두 값은 각각 쿼리 매개변수로 인코딩한다.
- [main.py](main.py)는 `/gs/<bucket>/<image>` 경로로 Images API의 `get_serving_url`을 호출한다.

성공 응답 예시

```json
{"image_url": "<serving-url>"}
```

| HTTP | 조건 | 응답 |
| --- | --- | --- |
| 200 | URL 발급 성공 | JSON의 `image_url` |
| 422 | 필수 인자 누락 또는 빈 값 | JSON의 `error` |
| 401 | Images API 접근 거부 | JSON의 `error` |
| 404 | 객체를 찾을 수 없음 | JSON의 `error` |
| 400 | 이미지 변환 실패 | JSON의 `error` |
| 405 | POST 요청 | Flask 기본 오류 응답 |

정확한 오류 문구는 [계약 테스트](tests/test_image_url_contract.py)에서 확인할 수 있다.

## 접근과 데이터 보호

이 핸들러에는 자체 사용자 인증이나 버킷 허용 목록이 없다. 배포 전에 호출자 접근 제어와
런타임 서비스 계정의 객체 접근 범위를 검토한다. 서빙 URL을 가진 사람이 이미지를 볼 수
있으므로 URL과 실제 객체 경로를 공개 로그나 이슈에 남기지 않는다.

최초 URL 발급 과정에서 객체 읽기 ACL과 메타데이터가 변경될 수 있다.
단순 상태 점검에는 인자 없는 GET을 사용한다. 이 요청은 422를 반환하며 실제 발급을 수행하지 않는다.

## 로컬 검증

Python 3.14가 설치된 환경에서 저장소 루트를 기준으로 실행한다.

```sh
(
  set -eu
  work="$(mktemp -d)"
  python3.14 -m venv "$work/venv"
  py="$work/venv/bin/python"
  "$py" -m pip install -r requirements.txt
  "$py" -m pip check
  "$py" -B -m unittest discover -s tests -p 'test_image_url_contract.py' -v
  "$py" -B -c 'from main import app; r = app.test_client().get("/image-url"); assert r.status_code == 422 and r.is_json'
)
```

계약 테스트는 SDK를 테스트 대역으로 교체한다. 마지막 명령은 별도 프로세스에서
실제 SDK와 WSGI 초기화를 확인한다. 두 검사 모두 이미지 URL을 발급하지 않는다.

## 배포 시 확인 사항

1. [app.yaml](app.yaml)의 Python 런타임과 Images·Blobstore 번들 서비스 설정을 지원하는
   Google Cloud CLI를 사용한다. 앱이 시작될 때 Flask에 `wrap_wsgi_app`이 적용되어야 한다.
2. [.gcloudignore](.gcloudignore)는 루트의 `app.yaml`, `main.py`, [requirements.txt](requirements.txt)만
   허용한다. 런타임 파일을 추가하면 허용 목록과 실제 업로드 대상을 함께 확인한다.
3. 대상 프로젝트와 서비스, 복구할 기존 버전을 확인한다. 새 버전 ID를 사용하고
   `--no-promote`와 `--no-stop-previous-version`을 명시해 기존 트래픽 분배를 유지한다.
4. 트래픽이 0%인 버전도 버전별 주소로 요청을 받을 수 있다. 요청을 처리한 버전을 확인하고
   합성 이미지로 기존 URL 표시, 신규 발급, 크기와 크롭 결과를 검증한 뒤 트래픽을 전환한다.

## 라이선스

원 프로젝트 [albertcht/python-gcs-image](https://github.com/albertcht/python-gcs-image)의
[MIT 라이선스](LICENSE)를 유지한다.
