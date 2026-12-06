# FindStorage

웹사이트의 메인 페이지와 리다이렉트 응답에서 클라우드 스토리지 주소를 찾는 Python CLI입니다. 같은 등록 도메인의 하위 호스트도 확인해 `public.example.com` 같은 사용자 지정 스토리지 주소를 탐지합니다.

## 설치

Python 3.10 이상이 필요합니다.

```sh
python -m pip install -e .
```

JavaScript 렌더링이 필요한 사이트는 헤드리스 모드를 설치합니다.

```sh
python -m pip install -e ".[headless]"
python -m playwright install chromium
```

## 사용

```sh
python -m findstorage mujikorea.co.kr
python -m findstorage urls.txt --json
python -m findstorage https://example.com --headless
```

`urls.txt`에는 URL을 한 줄에 하나씩 적습니다. 직접 입력과 목록 파일 모두 스킴을 생략하면 `https://`를 자동으로 붙입니다. 명시한 `http://`는 그대로 사용합니다. 빈 줄과 `#` 주석은 무시하며, 중복 입력은 한 번만 처리합니다. `--json`은 입력 URL별 결과를 JSON 배열로 출력합니다. `--no-custom-domains`로 하위 호스트 확인을 끌 수 있습니다. 전체 옵션은 `python -m findstorage --help`에서 확인하세요.

## 지원 서비스 (37개)

| 서비스 | 서비스 |
| --- | --- |
| AWS S3 | Google Cloud Storage |
| Cloudflare R2 | Azure Storage |
| Oracle Cloud Object Storage | DigitalOcean Spaces |
| Alibaba Cloud OSS | NAVER Cloud Object Storage |
| Backblaze B2 | IBM Cloud Object Storage |
| Wasabi | Akamai/Linode Object Storage |
| Vultr Object Storage | Hetzner Object Storage |
| Scaleway Object Storage | OVHcloud Object Storage |
| Tencent Cloud COS | Huawei Cloud OBS |
| Baidu Cloud BOS | Yandex Object Storage |
| IONOS Object Storage | Exoscale Object Storage |
| UpCloud Object Storage | KakaoCloud Object Storage |
| NHN Cloud Object Storage | Firebase Storage |
| Supabase Storage | Storj |
| Tigris Object Storage | Bunny Storage |
| DreamObjects | IDrive e2 |
| Volcengine TOS | Kingsoft KS3 |
| Qiniu Kodo | QingStor |
| Tianyi Cloud OOS |  |

사용자 지정 도메인에서는 응답 근거가 확인되는 MinIO, Ceph RGW 및 기타 S3 호환 스토리지도 탐지합니다.

## 탐지 범위

- 페이지 수집은 메인 문서와 HTTP 리다이렉트 응답으로 제한합니다. 링크를 따라가거나 외부 JS 파일을 수집하지 않습니다. `--headless`는 렌더링에 필요한 리소스를 불러오고 메인 프레임 DOM을 검사합니다.
- 사용자 지정 도메인은 같은 등록 도메인의 공개 IP 호스트만 확인합니다. 스토리지 응답 헤더 등 판정 근거가 없으면 결과에 포함하지 않습니다.
- 결과는 호스트마다 한 번, `https://public.mujikorea.co.kr`처럼 출처 주소만 출력합니다. 객체 경로는 표시하지 않습니다. CDN이 스토리지 응답 정보를 완전히 가리면 탐지하지 못할 수 있습니다.
