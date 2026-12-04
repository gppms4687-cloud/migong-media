"""미디어 공개 URL 만들기.

인스타 이미지·스레드 이미지는 API가 '공개 URL'에서 파일을 직접 가져가는 방식이라(공식 문서),
게시 직전에 파일을 어딘가에 올려 URL을 만들어야 한다.

- static: 이미 올려둔 폴더의 주소(PUBLIC_BASE_URL) + 파일 경로. 예) https://example.com/media
- repo:   이 코드가 든 공개 저장소의 raw 주소(PUBLIC_BASE_URL) + 저장소 안 파일 경로 (GitHub Actions 예약 게시용)
- s3:     S3 호환 저장소(AWS S3, Cloudflare R2 등)에 올리고 1시간짜리 서명 URL 발급. (boto3 필요)
"""
from __future__ import annotations

from pathlib import Path

from .config import Settings


class MediaHost:
    def __init__(self, s: Settings, dry_run: bool = True):
        self.s = s
        self.dry_run = dry_run

    def url_for(self, path: Path, key: str) -> str:
        if self.dry_run:
            return f"https://dry-run.invalid/{key}"
        if self.s.media_host == "static":
            if not self.s.public_base_url:
                raise RuntimeError("PUBLIC_BASE_URL이 필요합니다 (MEDIA_HOST=static)")
            return f"{self.s.public_base_url.rstrip('/')}/{key}"
        if self.s.media_host == "repo":
            # 공개 GitHub 저장소 자체에 out/ 파일이 들어 있는 경우: 저장소 안 경로 그대로 raw 주소로 쓴다
            if not self.s.public_base_url:
                raise RuntimeError("PUBLIC_BASE_URL이 필요합니다 (MEDIA_HOST=repo)")
            from .config import ROOT

            rel = Path(path).resolve().relative_to(ROOT).as_posix()
            return f"{self.s.public_base_url.rstrip('/')}/{rel}"
        if self.s.media_host == "s3":
            import boto3  # 선택 의존성

            s3 = boto3.client("s3", endpoint_url=self.s.s3_endpoint)
            obj = f"{self.s.s3_prefix}/{key}"
            ctype = "image/jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "video/mp4"
            s3.upload_file(str(path), self.s.s3_bucket, obj, ExtraArgs={"ContentType": ctype})
            return s3.generate_presigned_url("get_object", Params={"Bucket": self.s.s3_bucket, "Key": obj},
                                             ExpiresIn=3600)
        raise RuntimeError(f"알 수 없는 MEDIA_HOST: {self.s.media_host}")
