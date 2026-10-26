"""Thin Paddle jobs adapter. HTTP done, downloads, provenance and body validity differ."""

import json
import re
import time
from pathlib import PurePosixPath
from urllib.parse import quote, urlsplit

import httpx

from ultrakb.recognition_config import endpoint_identity

from .capture import capture_json
from .cloud_state import (
    admit_read,
    begin_submission,
    finish_read,
    previous_submission,
    update_submission,
)
from .ocr import GenerationProfile, OcrOutput
from .store import RecognitionStore


class CloudSubmissionUnknown(RuntimeError):
    """A previous POST may have been accepted; explicit resubmission is required."""


class CloudOCR:
    def __init__(
        self,
        root,
        identity,
        *,
        endpoint,
        api_key,
        model="PaddleOCR-VL-1.6",
        previous_request_id=None,
        resubmit_unknown=False,
        collect_only=False,
    ):
        endpoint_identity(endpoint)
        self.store = RecognitionStore(root, identity)
        self.endpoint, self.api_key, self.model = endpoint, api_key, model
        self.previous_request_id = previous_request_id
        self.resubmit_unknown = resubmit_unknown
        self.collect_only = collect_only

    @property
    def profile(self):
        return GenerationProfile(
            backend="cloud_full",
            engine="paddle-jobs",
            model=self.model,
            endpoint=self.endpoint,
            parameters={
                "adapter": "paddle-jobs-single-image-v1",
                "orientation": False,
                "unwarping": False,
                "image_block_ocr": True,
            },
        )

    def known_submission(self, image, request_id):
        source = self.previous_request_id or request_id
        row = previous_submission(self.store, source, image.digest)
        if row is None:
            if self.collect_only:
                raise ValueError("No known cloud job; asset collection never creates a job")
            return None
        if row[3] in {"dispatch_started", "unknown"} and (
            not self.resubmit_unknown or self.collect_only
        ):
            raise CloudSubmissionUnknown(
                "The previous cloud submission is unknown; no automatic POST"
            )
        if row[3] in {"dispatch_started", "unknown"}:
            return None
        if row[1] != self.endpoint:
            raise ValueError("The known cloud job requires its original paired endpoint")
        return row

    def __call__(self, image, attempt):
        if not self.api_key:
            raise ValueError("The OCR endpoint has no matching captured key")
        attempt.check_stop()
        captures = []
        previous = self.known_submission(image, attempt.request_id)
        submission = previous[0] if previous else attempt.attempt_id
        filename = "input-" + image.digest + ".png"
        headers = {"Authorization": "Bearer " + self.api_key}
        with httpx.Client(follow_redirects=False, trust_env=False) as client:
            if previous is None:
                begin_submission(attempt, self.endpoint, self.model, image.digest)
                try:
                    with client.stream(
                        "POST",
                        self.endpoint,
                        headers=headers,
                        data={
                            "model": self.model,
                            "optionalPayload": json.dumps(
                                {
                                    "useDocOrientationClassify": False,
                                    "useDocUnwarping": False,
                                    "useOcrForImageBlock": True,
                                    "returnMarkdownImages": True,
                                }
                            ),
                        },
                        files={"file": (filename, image.pixels, "image/png")},
                        timeout=min(30, attempt.remaining_seconds),
                    ) as response:
                        data = bytearray()
                        for chunk in response.iter_bytes():
                            attempt.check_stop()
                            if len(data) + len(chunk) > attempt.runtime.settings.max_output_bytes:
                                raise ValueError("OCR POST response exceeds its fixed byte limit")
                            data.extend(chunk)
                        raw = bytes(data)
                        captured = self._capture(raw, attempt, "submission", captures)
                        self._status(response, attempt)
                        response.raise_for_status()
                    value = json.loads(raw)
                    job_id = value["data"]["jobId"]
                    if (
                        not isinstance(job_id, str)
                        or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job_id) is None
                    ):
                        raise ValueError("The service returned an invalid job identity")
                    update_submission(
                        attempt,
                        submission,
                        state="job_known",
                        job_id=job_id,
                        capture=captured.digest,
                    )
                except BaseException:
                    update_submission(attempt, submission, state="unknown")
                    raise
            else:
                from .cloud_state import retain_continuation

                retain_continuation(attempt, submission)
                job_id = previous[4]
            while True:
                attempt.check_stop()
                raw = self._get(
                    client,
                    self.endpoint
                    + ("" if self.endpoint.endswith("/") else "/")
                    + quote(job_id, safe=""),
                    attempt,
                    headers=headers,
                    kind="poll",
                )
                captured = self._capture(raw, attempt, "query", captures)
                value = json.loads(raw)
                state = value.get("data", {}).get("state")
                if value.get("data", {}).get("jobId", job_id) != job_id:
                    raise ValueError("The cloud response identifies a different job")
                if state == "failed":
                    update_submission(attempt, submission, state="failed", capture=captured.digest)
                    raise ValueError(
                        "The cloud job failed; progress counts do not prove successful pages"
                    )
                if state == "done":
                    update_submission(attempt, submission, state="done", capture=captured.digest)
                    url = value["data"]["resultUrl"]["jsonUrl"]
                    break
                if state not in {"pending", "running"}:
                    raise ValueError("Unknown cloud job state")
                until = time.monotonic() + attempt.runtime.settings.poll_interval
                while time.monotonic() < until:
                    attempt.check_stop()
                    time.sleep(min(0.05, max(0, until - time.monotonic())))
            raw = self._get(client, url, attempt, headers={}, kind="download")
            sanitized = []
            candidates = []
            for ordinal, line in enumerate(raw.splitlines()):
                if not line.strip():
                    continue
                captured = self._capture(line, attempt, f"result/line/{ordinal}", captures)
                sanitized.append(
                    self.store.read_input(
                        attempt.request_id, captured.digest, attempt.runtime.owner
                    )
                )
                row = json.loads(line)
                pages = row.get("result", {}).get("layoutParsingResults")
                if not isinstance(pages, list):
                    raise ValueError("Cloud result has no explicit page container")
                candidates.extend(pages)
            if len(candidates) != 1:
                raise ValueError(
                    "A single-image submission requires exactly one verified result page"
                )
            page = candidates[0]
            pruned = page.get("prunedResult", {})
            index, path = pruned.get("page_index"), pruned.get("input_path")
            mapped = index == 0 or isinstance(path, str) and PurePosixPath(path).name == filename
            if index is not None and (type(index) is not int or index != 0):
                mapped = False
            if path is not None and (
                not isinstance(path, str) or PurePosixPath(path).name != filename
            ):
                mapped = False
            markdown = page.get("markdown", {})
            text = markdown.get("text")
            if not isinstance(text, str):
                raise ValueError("Cloud result has no textual Markdown candidate")
            from .cloud_assets import retain_markdown_assets

            text, image_assets, assets_complete, required_assets = retain_markdown_assets(
                text,
                markdown.get("images", {}),
                lambda resource: self._get(client, resource, attempt, headers={}, kind="download"),
                limit=attempt.runtime.settings.max_output_bytes,
            )
            captures.extend(image_assets)
            from .capture import sanitize_text

            text = sanitize_text(text, secrets=(self.api_key,))
            return OcrOutput(
                text=text,
                raw=b"\n".join(sanitized),
                assets=tuple(captures),
                profile=self.profile.model_copy(
                    update={"deployment_version": value.get("data", {}).get("modelVersion")}
                ),
                body_verified=bool(mapped and required_assets),
                page_verified=bool(mapped),
                structural_gaps=(() if mapped else ("Original page identity was not verified",))
                + (() if required_assets else ("Required image slots are missing",)),
                archive_status="complete" if assets_complete else "partial",
                format="jsonl",
                content_format="markdown",
            )

    def _capture(self, raw, attempt, stage, captures):
        if len(raw) > attempt.runtime.settings.max_output_bytes:
            raise ValueError("OCR capture exceeds the captured output limit")
        media = "application/json"
        try:
            sanitized, assets = capture_json(
                raw,
                secrets=(self.api_key,),
                max_asset_bytes=attempt.runtime.settings.max_output_bytes,
            )
        except (ValueError, IndexError):
            from .capture import sanitize_text

            text = sanitize_text(
                raw.decode("utf-8", errors="backslashreplace"), secrets=(self.api_key,)
            )
            text = re.sub(
                r"(?i)(authorization|api[-_]?key|access_token|password)\s*[:=]\s*[^\s,;}]+",
                r"\1=[redacted]",
                text,
            )
            sanitized, assets, media = text.encode(), (), "text/plain"
        captures.append((stage, sanitized, media))
        captures.extend((stage + pointer, payload, media) for pointer, payload, media in assets)
        return self.store.asset(attempt.request_id, sanitized, media, attempt.runtime.owner)

    def _get(self, client, url, attempt, *, headers, kind):
        parts = urlsplit(url)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username
            or parts.password
        ):
            raise ValueError("Invalid OCR result URL")
        for retry in range(3):
            event, limit = admit_read(attempt, kind)
            data = bytearray()
            with client.stream(
                "GET", url, headers=headers, timeout=min(30, attempt.remaining_seconds)
            ) as response:
                for chunk in response.iter_bytes():
                    attempt.check_stop()
                    if len(data) + len(chunk) > limit:
                        raise ValueError("OCR response exceeds its reserved byte limit")
                    data.extend(chunk)
                finish_read(attempt, event, len(data))
                self._status(response, attempt)
                if response.status_code >= 400:
                    self._capture(bytes(data), attempt, "http-error", [])
                if response.status_code not in {429, 500, 502, 503, 504} or retry == 2:
                    response.raise_for_status()
                    return bytes(data)
            until = time.monotonic() + min(0.2 * (retry + 1), attempt.remaining_seconds)
            while time.monotonic() < until:
                attempt.check_stop()
                time.sleep(min(0.05, max(0, until - time.monotonic())))
        raise AssertionError("Unreachable OCR GET retry")

    def _status(self, response, attempt):
        from .policy import digest

        return self.store.asset(
            attempt.request_id,
            json.dumps(
                {
                    "http_status": response.status_code,
                    "method": response.request.method,
                    "url_digest": digest(str(response.request.url)),
                    "content_type": response.headers.get("content-type"),
                }
            ).encode(),
            "application/json",
            attempt.runtime.owner,
        )
