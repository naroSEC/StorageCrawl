# FindStorage

웹사이트의 **첫 문서와 HTTP 리다이렉트 응답**에서 클라우드 오브젝트 스토리지 주소를 찾는 Python CLI입니다. 같은 루트 도메인의 하위 도메인이 페이지에 나타나면 해당 호스트의 응답을 확인하여 사용자 지정 스토리지 도메인도 찾습니다. URL을 직접 전달하거나, 한 줄에 URL 하나가 적힌 UTF-8 파일을 전달할 수 있습니다. 같은 URL이 중복되면 한 번만 방문합니다.

## 설치

Python 3.10 이상에서 실행합니다. 루트 도메인을 정확히 구분하기 위해 `tldextract`의 내장 Public Suffix List를 사용합니다. 실행 중 접미사 목록을 인터넷에서 내려받지 않습니다.

```sh
python -m pip install -e .
```

JavaScript가 DOM에 주소를 삽입하는 사이트를 검사하려면 선택적으로 Chromium을 설치합니다.

```sh
python -m pip install -e ".[headless]"
python -m playwright install chromium
```

## 사용법

```sh
python -m findstorage https://example.com
python -m findstorage urls.txt
python -m findstorage https://example.com urls.txt --json
python -m findstorage urls.txt --headless --wait-ms 2000 --json
python -m findstorage https://mujikorea.co.kr --json
```

설치 후 실행 파일 경로가 `PATH`에 있으면 `findstorage` 명령도 사용할 수 있습니다. 프로젝트 폴더에서는 의존성을 설치한 뒤 `python -m findstorage`로 실행할 수 있습니다. URL 목록 파일은 빈 줄과 `#`로 시작하는 줄을 무시합니다. `--json`은 입력 URL별 결과가 담긴 JSON 배열을 출력합니다. 각 결과에는 `input_url`, 방문한 문서의 `visited`, 탐지한 `matches`와 각 주소가 나온 `found_on`, 호스트 판정 내역 `probes`, `errors`, `probe_warnings`, `truncated_pages`가 들어 있습니다. 사용자 지정 도메인의 `matches`에는 판정 근거인 `evidence`가 포함됩니다.

기본 페이지 수집은 요청한 문서와 그 **HTTP 301/302/303/307/308 리다이렉트 체인**의 응답 본문, 방문 URL과 리다이렉트 `Location` 주소만 읽습니다. HTML 링크를 따라가지 않으며 `<script src>`, 이미지, CSS 파일도 수집하지 않습니다. 그 문서에 나온 절대 URL 중 원래 사이트와 **등록 가능한 루트 도메인**이 같은 다른 호스트만 골라 `/`에 요청을 보내 스토리지 응답인지 확인합니다. HTTPS를 먼저 확인하고, 페이지에 HTTP 주소도 있으면 필요할 때 HTTP를 확인합니다. 루트만으로 판별되지 않으면 메인 페이지에 이미 나온 이미지 등 자산 URL 하나에 `HEAD` 요청을 보낼 수 있습니다. 자동 확인에서는 공개 IP로 해석되는 호스트만 연결하고 확인한 IP에 연결을 고정합니다. 호스트 확인 요청에서는 리다이렉트를 따라가지 않습니다. 응답의 `Server`, S3/Azure/Google/OSS 전용 헤더와 오류 형식처럼 구체적인 근거가 있어야 스토리지로 분류합니다. CDN 헤더나 일반적인 `AccessDenied` 문구만으로 분류하지 않습니다.

`--headless`에서는 일반 모드의 결과에 Chromium의 **렌더링된 메인 프레임 DOM**과 중간 문서의 응답을 합칩니다. Chromium은 렌더링에 필요한 스크립트와 기타 리소스를 요청할 수 있지만, 이 리소스의 응답 본문이나 링크된 페이지는 탐지 대상으로 삼지 않습니다. iframe 문서, 팝업 문서, 사전 로드 대상 페이지는 차단합니다. 헤드리스 모드는 일반 HTTP 방문과 브라우저 방문을 각각 한 번씩 수행합니다. 따라서 사이트 방문 수가 중요하면 일반 모드를 사용하세요.

기본값은 메인 페이지 요청당 15초, 최대 리다이렉트 10회, 응답당 5 MiB, 렌더링 대기 1.5초, 하위 호스트 확인당 5초와 최대 100개 호스트입니다. `--timeout`, `--max-redirects`, `--max-bytes`, `--wait-ms`, `--probe-timeout`, `--max-hosts`로 조정할 수 있습니다. `--no-custom-domains`는 하위 호스트 확인을 끕니다. 메인 응답이 제한보다 길면 앞부분만 검사하고 `truncated_pages`에 기록합니다. 종료 코드는 정상 처리 시 `0`, 하나 이상의 메인 페이지 방문 실패 시 `1`, 입력 또는 헤드리스 설정 오류 시 `2`입니다. 하위 호스트 확인 실패는 `probe_warnings`에 기록하며 다른 결과를 버리지 않습니다.

## 탐지 대상

공급업체가 소유한 호스트명을 기준으로 다음 주소 형식을 식별합니다. `<bucket>`, `<region>` 등은 주소의 변수입니다. 가상 호스트 방식과 경로 방식, 공개 웹사이트/CDN 엔드포인트를 해당 공급업체가 제공할 때 함께 지원합니다.

| 서비스 | 대표 호스트 또는 경로 |
| --- | --- |
| AWS S3 | `<bucket>.s3.<region>.amazonaws.com`, `s3.<region>.amazonaws.com/<bucket>`, website, accelerate, access point, S3 Express, 중국 리전 |
| Google Cloud Storage | `storage.googleapis.com/<bucket>`, `<bucket>.storage.googleapis.com`, `storage.cloud.google.com`, mTLS 및 content-storage 엔드포인트 |
| Cloudflare R2 | `<account>.r2.cloudflarestorage.com`, `*.r2.dev` |
| Azure Storage | `<account>.blob.core.windows.net`, `dfs`, `web`, Azure DNS zone, 중국·미국 정부·독일 엔드포인트 |
| Oracle Cloud Object Storage | `objectstorage.<region>.oraclecloud.com`, `oraclegovcloud.com`, `swiftobjectstorage`, S3 호환 및 전용 도메인 |
| DigitalOcean Spaces | `<bucket>.<region>.digitaloceanspaces.com`, CDN 엔드포인트 |
| Alibaba Cloud OSS | `<bucket>.oss-<region>.aliyuncs.com`, accelerate/internal/dual-stack |
| NAVER Cloud Object Storage | `<region>.object.ncloudstorage.com`, `ncpstorage.com` |
| Backblaze B2 | `f000.backblazeb2.com/file/<bucket>`, `s3.<region>.backblazeb2.com` |
| IBM Cloud Object Storage | `s3.<region>.cloud-object-storage.appdomain.cloud` |
| Wasabi | `s3.<region>.wasabisys.com` |
| Akamai/Linode Object Storage | `<bucket>.<region>.linodeobjects.com` |
| Vultr Object Storage | `<bucket>.<region>.vultrobjects.com` |
| Hetzner Object Storage | `<bucket>.<region>.your-objectstorage.com` |
| Scaleway Object Storage | `s3.<region>.scw.cloud` |
| OVHcloud Object Storage | `s3.<region>.io.cloud.ovh.net`, 기존 `s3.<region>.cloud.ovh.net`, Swift `storage.<region>.cloud.ovh.net` |
| Tencent Cloud COS | `cos.<region>.myqcloud.com`, website/accelerate |
| Huawei Cloud OBS | `obs.<region>.myhuaweicloud.com`, website |
| Baidu Cloud BOS | `*.bcebos.com` |
| Yandex Object Storage | `storage.yandexcloud.net` |
| IONOS Object Storage | `s3.<region>.ionoscloud.com`, website |
| Exoscale Object Storage | `sos-<zone>.exo.io`, `exoscale-cdn.com` |
| UpCloud Object Storage | `<service-id>.upcloudobjects.com` |
| KakaoCloud Object Storage | `objectstorage.<region>.kakaocloud.com` |
| NHN Cloud Object Storage | `<region>-api-object-storage.nhncloudservice.com` |
| Firebase Storage | `firebasestorage.googleapis.com/v0/b/<bucket>/o/…` |
| Supabase Storage | `<project>.supabase.co/storage/v1/object/…` |
| Storj | `link.storjshare.io`, `gateway.storjshare.io` |
| Tigris Object Storage | `<bucket>.t3.tigrisfiles.io`, `tigrisbucket.io`, `tigrisblob.io`, 기존 `t3.storage.dev` |
| Bunny Storage | `storage.bunnycdn.com/<zone>`, 지역별 API와 S3 엔드포인트 |
| DreamObjects | `<bucket>.s3.<region>.dream.io`, `objects-<region>.dream.io` |
| IDrive e2 | `s3.<region>.idrivee2.com`, 기존 `idrivee2-<n>.com` |
| Volcengine TOS | `<bucket>.tos-<region>.volces.com`, `tos-s3-<region>.volces.com` |
| Kingsoft KS3 | `<bucket>.ks3-<region>.ksyuncs.com`, 기존 `kss.ksyun.com` |
| Qiniu Kodo | `s3.<region>.qiniucs.com` |
| QingStor | `<bucket>.<zone>.qsstor.com`, `s3.<zone>.qsstor.com` |
| Tianyi Cloud OOS | `<bucket>.oos-<region>.ctyunapi.cn` |

HTML 엔터티, JavaScript의 이스케이프된 슬래시(`\/`, `\u002F`) 및 퍼센트 인코딩된 주소도 처리합니다. 출력 주소에서 쿼리 문자열과 프래그먼트를 제거하므로 서명 URL의 토큰은 출력하지 않습니다.

사용자 지정 도메인도 응답에 스토리지 특유의 근거가 있으면 탐지합니다. CDN 등이 응답 헤더를 완전히 가리는 경우에는 저장소 여부를 확정할 수 없습니다. 같은 루트 도메인이 아니거나 페이지의 소스·렌더링된 DOM에 나타나지 않는 주소는 하위 호스트 확인 대상으로 삼지 않습니다. 자체 운영 S3 호환 서버는 공급업체를 특정할 수 없으면 `S3-compatible object storage`로 표시합니다.

사용자 지정 도메인 판정 참고 자료: [AWS S3 오류 응답](https://docs.aws.amazon.com/AmazonS3/latest/API/API_Error.html), [CloudFront 원본 종류](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/DownloadDistS3AndCustomOrigins.html), [Azure Blob 응답 헤더](https://learn.microsoft.com/en-us/rest/api/storageservices/get-blob), [Google Cloud Storage 응답 헤더](https://docs.cloud.google.com/storage/docs/xml-api/reference-headers), [Backblaze B2 응답 헤더](https://www.backblaze.com/apidocs/b2-download-file-by-id), [tldextract의 Public Suffix List](https://pypi.org/project/tldextract/).

주요 주소 형식 참고 자료: [AWS S3](https://docs.aws.amazon.com/AmazonS3/latest/userguide/VirtualHosting.html), [Google Cloud Storage](https://docs.cloud.google.com/storage/docs/request-endpoints), [Cloudflare R2](https://developers.cloudflare.com/r2/buckets/public-buckets/), [Azure](https://learn.microsoft.com/en-us/azure/storage/common/storage-account-overview), [Oracle](https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/s3compatibleapi.htm), [DigitalOcean](https://docs.digitalocean.com/products/spaces/details/features/), [Alibaba OSS](https://help.aliyun.com/en/oss/user-guide/access-oss-via-bucket-domain-name), [NAVER](https://api.ncloud-docs.com/docs/en/storage-objectstorage), [Backblaze B2](https://www.backblaze.com/docs/cloud-storage-present-a-branded-s3-endpoint).

추가 공급업체 참고 자료: [Tigris](https://www.tigrisdata.com/blog/public-bucket-domains), [Bunny](https://bunny.net/docs/storage/http), [DreamObjects](https://help.dreamhost.com/hc/en-us/articles/115001494772-DreamObjects-Bucket-Names), [IDrive e2](https://www.idrive.com/s3-storage-e2/e2-endpoint-urls), [Volcengine TOS](https://docs.volcengine.com/docs/torch-object-storage/regions-and-endpoints?lang=en), [Kingsoft KS3](https://endocs.ksyun.com/documents/37089), [Qiniu Kodo](https://developer.qiniu.com/kodo/4088/s3-access-domainname), [QingStor](https://docsv4.qingcloud.com/user_guide/storage/object_storage/s3/examples/), [Tianyi Cloud OOS](https://www.ctyun.cn/document/10026693/10329978).

## 테스트

```sh
python -m unittest discover -s tests -v
```
