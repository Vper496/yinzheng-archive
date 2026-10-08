"""Public HTTP upload probe; no model calls, and successful sessions are deleted."""
import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path


def upload(base, files):
    boundary = "yinzheng-nginx-upload-probe-20261008"
    chunks = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="crime_id"\r\n\r\ncrime224\r\n'.encode()
    ]
    for name, data in files:
        chunks.extend([
            f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode(),
            data, b"\r\n",
        ])
    chunks.append(f"--{boundary}--\r\n".encode())
    body = b"".join(chunks)
    request = urllib.request.Request(
        base + "/sessions", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    started = time.monotonic()
    try:
        response = urllib.request.urlopen(request, timeout=180)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read()
        status, content_type = response.status, response.headers.get("Content-Type", "")
    data = json.loads(raw) if "application/json" in content_type else None
    result = {
        "file_bytes": [len(data) for _, data in files], "request_bytes": len(body),
        "status": status, "content_type": content_type,
        "elapsed_s": round(time.monotonic() - started, 3),
    }
    if status == 200:
        sid, token = data["session_id"], data["session_token"]
        try:
            materials = data["materials"]
            result["materials"] = len(materials)
            result["origins"] = sorted({m.get("text_origin", "") for m in materials})
            full_text = []
            for material in materials:
                read = urllib.request.Request(
                    base + "/materials/" + material["material_id"],
                    headers={"X-Session-Token": token},
                )
                with urllib.request.urlopen(read, timeout=30) as response:
                    full_text.append(json.load(response)["text"])
            result["expected_text_present"] = "79.5万元" in "".join(full_text)
        finally:
            delete = urllib.request.Request(
                base + "/sessions/" + sid, method="DELETE",
                headers={"X-Session-Token": token},
            )
            with urllib.request.urlopen(delete, timeout=30) as response:
                result["delete_status"] = response.status
    elif data is not None:
        result["error"] = data
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://49.233.87.80/api/v1")
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--phase", choices=["before", "after"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = {"phase": args.phase}
    scan = upload(args.base_url, [("large-scan.pdf", args.sample.read_bytes())])
    report["valid_large_scan"] = scan
    if args.phase == "after":
        report["single_over_10_mib"] = upload(
            args.base_url, [("oversize.txt", b"X" * (11 * 1024 * 1024))]
        )
        report["batch_over_25_mib"] = upload(
            args.base_url, [(f"part-{i}.txt", b"X" * (9 * 1024 * 1024)) for i in range(3)]
        )
        report["passed"] = (
            scan["status"] == 200 and scan.get("delete_status") == 200
            and "ocr" in scan.get("origins", []) and scan.get("expected_text_present")
            and all(
                report[k]["status"] == 413
                and "application/json" in report[k]["content_type"]
                and report[k].get("error", {}).get("code") == "upload_limit"
                for k in ("single_over_10_mib", "batch_over_25_mib")
            )
        )
    else:
        report["reproduced_nginx_limit"] = scan["status"] == 413 and "text/html" in scan["content_type"]
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
