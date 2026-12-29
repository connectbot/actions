"""Synchronize only ConnectBot's localized Google Play text."""
import difflib
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

EDITS = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications/org.connectbot/edits"
FIELDS = {
    "title": ("title.txt", 30),
    "shortDescription": ("short-description.txt", 80),
    "fullDescription": ("full-description.txt", 4000),
}


def load(root):
    if any(p.is_symlink() for p in (root, root.parent)) or not (root / "en-US").is_dir():
        raise ValueError("Expected a real google-play/listings directory including en-US")
    result = {}
    for directory in sorted(root.iterdir()):
        locale = directory.name
        if (directory.is_symlink() or not directory.is_dir()
                or not re.fullmatch(r"[a-z]{2,3}(-[A-Z]{2}|-[0-9]{3})?", locale)):
            raise ValueError(f"Invalid locale directory {locale!r}")
        if {p.name for p in directory.iterdir()} != {name for name, _ in FIELDS.values()}:
            raise ValueError(f"{locale} must contain exactly the three listing files")
        result[locale] = {}
        for field, (filename, limit) in FIELDS.items():
            path = directory / filename
            if path.is_symlink() or not path.is_file() or path.stat().st_size > limit * 4 + 2:
                raise ValueError(f"Invalid file or oversized text in {path}")
            text = path.read_text(encoding="utf-8").removesuffix("\n")
            if (not text.strip() or len(text) > limit or "\x00" in text or "\ufeff" in text
                    or (field != "fullDescription" and "\n" in text)):
                raise ValueError(f"Invalid {path} (required, maximum {limit} characters)")
            result[locale][field] = text
    return result


def request(method, suffix, body=None):
    req = Request(EDITS + suffix, method=method,
                  data=json.dumps(body).encode() if body is not None else None,
                  headers={"Authorization": "Bearer " + os.environ["GOOGLE_PLAY_ACCESS_TOKEN"],
                           "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except HTTPError as exc:
        raise RuntimeError(f"Play {method} {suffix} failed (HTTP {exc.code}). "
                           "Check Play Console before starting a new preview.") from exc


def plan(local, remote):
    changes = {}
    for locale, fields in local.items():
        current = remote.get(locale, {})
        diff = {key: [current.get(key, ""), value] for key, value in fields.items()
                if current.get(key) != value}
        if diff:
            changes[locale] = diff
    return changes


def describe(changes):
    lines = [f"### Google Play text · {len(changes)} changed locales\n"]
    for locale, fields in changes.items():
        lines.append(f"#### {locale}\n")
        for key, (before, after) in fields.items():
            diff = difflib.unified_diff(before.split("\n"), after.split("\n"),
                                        "Play", "Git", lineterm="")
            lines.append(f"**{key}**\n<pre>{html.escape(chr(10).join(diff))}</pre>\n")
    return "\n".join(lines)


def sync(local, publish, approved, api=request):
    edit = "/" + api("POST", "", {})["id"]
    committed = False
    try:
        listings = api("GET", edit + "/listings")["listings"]
        remote = {item["language"]: item for item in listings}
        changes = plan(local, remote)
        digest = hashlib.sha256(json.dumps(changes, sort_keys=True).encode()).hexdigest()
        if publish and digest != approved:
            raise ValueError("Listing changes differ from the preview. Start a new run.")
        if publish and changes:
            for locale, fields in changes.items():
                path = edit + "/listings/" + locale
                body = {k: pair[1] for k, pair in fields.items()}
                # PATCH preserves unmanaged fields such as the promo video.
                api("PATCH" if locale in remote else "PUT", path, body)
            api("POST", edit + ":validate")
            api("POST", edit + ":commit?changesInReviewBehavior=ERROR_IF_IN_REVIEW")
            committed = True
        return changes, digest
    finally:
        if not committed:
            failed = sys.exc_info()[0] is not None
            try:
                api("DELETE", edit)
            except Exception:
                if not failed:
                    raise
                print("Could not discard the temporary Play edit.", file=sys.stderr)


def main(mode):
    local = load(Path("google-play/listings"))
    print(f"Validated {len(local)} locales.")
    if mode == "validate":
        return
    if mode not in ("preview", "publish"):
        raise ValueError("Unknown operation")
    changes, digest = sync(local, mode == "publish", os.getenv("APPROVED_PLAN"))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
        print(describe(changes), file=out)
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print("plan=" + (digest if changes else ""), file=out)


if __name__ == "__main__":
    main(sys.argv[1])
