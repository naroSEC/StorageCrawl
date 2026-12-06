"""Examples from documented provider-owned object-storage endpoints."""

import unittest

from findstorage.extract import extract_storage_urls


class ProviderMatrixTests(unittest.TestCase):
    def test_provider_endpoints(self):
        examples = {
            "AWS S3": [
                "https://bucket.s3-accelerate.amazonaws.com/key",
                "https://bucket.s3.cn-north-1.amazonaws.com.cn/key",
            ],
            "Google Cloud Storage": [
                "https://storage.mtls.googleapis.com/bucket/key",
                "https://content-storage.googleapis.com/download/storage/v1/b/bucket/o/key",
                "https://www.googleapis.com/storage/v1/b/bucket/o/key",
            ],
            "Cloudflare R2": ["https://pub-123.r2.dev/key"],
            "Azure Storage": [
                "https://acct.z1.blob.storage.azure.net/container/key",
                "https://acct.blob.core.usgovcloudapi.net/container/key",
            ],
            "Oracle Cloud Object Storage": [
                "https://objectstorage.us-langley-1.oraclegovcloud.com/n/ns/b/bucket/o/key",
                "https://ns.compat.objectstorage.us-ashburn-1.oraclecloud.com/bucket/key",
            ],
            "DigitalOcean Spaces": ["https://bucket.nyc3.cdn.digitaloceanspaces.com/key"],
            "Alibaba Cloud OSS": ["https://bucket.oss-cn-hangzhou.aliyuncs.com/key"],
            "NAVER Cloud Object Storage": ["https://jp.object.ncpstorage.com/bucket/key"],
            "Backblaze B2": ["https://bucket.s3.us-west-004.backblazeb2.com/key"],
            "IBM Cloud Object Storage": ["https://s3.us-south.cloud-object-storage.appdomain.cloud/bucket/key"],
            "Wasabi": ["https://bucket.s3.us-east-1.wasabisys.com/key"],
            "Akamai/Linode Object Storage": ["https://bucket.us-east-1.linodeobjects.com/key"],
            "Vultr Object Storage": ["https://bucket.ewr1.vultrobjects.com/key"],
            "Hetzner Object Storage": ["https://bucket.fsn1.your-objectstorage.com/key"],
            "Scaleway Object Storage": ["https://bucket.s3.fr-par.scw.cloud/key"],
            "OVHcloud Object Storage": ["https://s3.gra.cloud.ovh.net/bucket/key"],
            "Tencent Cloud COS": ["https://bucket-123.cos.ap-guangzhou.myqcloud.com/key"],
            "Huawei Cloud OBS": ["https://bucket.obs.cn-north-4.myhuaweicloud.com/key"],
            "Baidu Cloud BOS": ["https://bucket.bj.bcebos.com/key"],
            "Yandex Object Storage": ["https://storage.yandexcloud.net/bucket/key"],
            "IONOS Object Storage": ["https://s3.eu-central-1.ionoscloud.com/bucket/key"],
            "Exoscale Object Storage": ["https://bucket.sos-ch-gva-2.exo.io/key"],
            "UpCloud Object Storage": ["https://bucket.service-id.upcloudobjects.com/key"],
            "KakaoCloud Object Storage": ["https://objectstorage.kr-central-2.kakaocloud.com/v1/project/bucket/key"],
            "NHN Cloud Object Storage": ["https://kr1-api-object-storage.nhncloudservice.com/v1/AUTH_x/container/key"],
            "Firebase Storage": ["https://firebasestorage.googleapis.com/v0/b/bucket/o/key"],
            "Supabase Storage": ["https://project.supabase.co/storage/v1/object/public/bucket/key"],
            "Storj": ["https://link.storjshare.io/raw/access/bucket/key"],
            "Tigris Object Storage": ["https://bucket.t3.tigrisfiles.io/key"],
            "Bunny Storage": ["https://storage.bunnycdn.com/zone/key"],
            "DreamObjects": ["https://bucket.s3.us-east-005.dream.io/key"],
            "IDrive e2": ["https://s3.us-east-1.idrivee2.com/bucket/key"],
            "Volcengine TOS": ["https://bucket.tos-cn-beijing.volces.com/key"],
            "Kingsoft KS3": ["https://bucket.ks3-cn-beijing.ksyuncs.com/key"],
            "Qiniu Kodo": ["https://space.s3.cn-east-1.qiniucs.com/key"],
            "QingStor": ["https://bucket.pek3a.qsstor.com/key"],
            "Tianyi Cloud OOS": ["https://bucket.oos-cn-huabei-1.ctyunapi.cn/key"],
        }
        for provider, urls in examples.items():
            for url in urls:
                with self.subTest(provider=provider, url=url):
                    self.assertIn((provider, url), {
                        (match.provider, match.url) for match in extract_storage_urls(url)
                    })

    def test_encoded_urls_do_not_create_false_or_truncated_matches(self):
        urls = extract_storage_urls(
            '"https%3A%2F%2Fbucket.s3.amazonaws.com%2Fimg.png" '
            '"https://bucket.s3.amazonaws.com/file%20name.txt"'
        )
        self.assertEqual(
            {item.url for item in urls},
            {
                "https://bucket.s3.amazonaws.com/img.png",
                "https://bucket.s3.amazonaws.com/file%20name.txt",
            },
        )

    def test_provider_websites_and_unrelated_google_apis_are_excluded(self):
        source = " ".join([
            "https://www.backblazeb2.com/support",
            "https://docs.supabase.co/storage/v1/object/public/a/b",
            "https://www.googleapis.com/oauth2/v1/userinfo",
            "https://www.googleusercontent.com/download/storage/v1/b/a/o/b",
        ])
        self.assertEqual(extract_storage_urls(source), [])

    def test_nested_and_adjacent_urls(self):
        source = (
            "https://example.com/proxy?url=https://bucket.s3.amazonaws.com/a.png "
            "background:url(https://bucket.s3.amazonaws.com/b.png),"
            "url(https://storage.googleapis.com/photos/c.png)"
        )
        self.assertEqual(
            {match.url for match in extract_storage_urls(source)},
            {
                "https://bucket.s3.amazonaws.com/a.png",
                "https://bucket.s3.amazonaws.com/b.png",
                "https://storage.googleapis.com/photos/c.png",
            },
        )


if __name__ == "__main__":
    unittest.main()
