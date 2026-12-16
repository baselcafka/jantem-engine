"""One-off diagnostic: can this runner dispatch a workflow, and with which token?

Prints what each token can do, without starting a real job: the dispatch call is
made against a workflow file that does not exist, so a 404 means "authorised but
no such workflow" and a 403 means "not allowed to dispatch".
"""
import json
import os
import urllib.error
import urllib.request

REPO = os.environ.get("ENGINE_REPO", "baselcafka/jantem-engine")


def _get(path, token):
    req = urllib.request.Request(
        f"https://api.github.com{path}",
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "User-Agent": "jantem-diag"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, dict(r.headers), r.read()[:400]
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read()[:400]
    except Exception as exc:  # noqa: BLE001
        return None, {}, str(exc).encode()


def _dispatch_probe(token):
    body = json.dumps({"ref": "main"}).encode()
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/actions/workflows/__diag_nonexistent__.yml/dispatches",
        data=body, method="POST",
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "User-Agent": "jantem-diag", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()[:400]
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()[:400]
    except Exception as exc:  # noqa: BLE001
        return None, str(exc).encode()


def main():
    tokens = [("WATCH_TOKEN", os.environ.get("WATCH_TOKEN")),
              ("STATUS_TOKEN", os.environ.get("STATUS_TOKEN"))]
    for label, token in tokens:
        if not token:
            print(f"[diag] {label}: NOT SET")
            continue
        # a public log must never carry part of a token, not even its prefix
        print(f"[diag] {label}: set, length {len(token)}")
        code, headers, body = _get(f"/repos/{REPO}", token)
        print(f"[diag] {label} GET /repos -> {code}, scopes={headers.get('x-oauth-scopes')!r}")
        code, body = _dispatch_probe(token)
        print(f"[diag] {label} dispatch probe -> {code} {body[:200]!r}")
    print(f"[diag] GITHUB_TOKEN present: {bool(os.environ.get('GITHUB_TOKEN'))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
