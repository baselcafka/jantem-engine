"""Minimal Google Drive client (stdlib only): refresh token -> access token."""
import json
import os
import urllib.parse
import urllib.error
import urllib.request
import uuid

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"


class Drive:
    def __init__(self, client_id=None, client_secret=None, refresh_token=None):
        self.client_id = client_id or os.environ["GOOGLE_CLIENT_ID"]
        self.client_secret = client_secret or os.environ["GOOGLE_CLIENT_SECRET"]
        self.refresh_token = refresh_token or os.environ["GOOGLE_REFRESH_TOKEN"]
        self._token = None

    # --- auth -------------------------------------------------------------
    def token(self):
        if self._token:
            return self._token
        data = urllib.parse.urlencode({
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "refresh_token": self.refresh_token,
            "grant_type": "refresh_token",
        }).encode()
        req = urllib.request.Request(TOKEN_URL, data=data)
        with urllib.request.urlopen(req, timeout=60) as r:
            self._token = json.load(r)["access_token"]
        return self._token

    def _req(self, url, method="GET", body=None, headers=None, raw=False):
        h = {"Authorization": f"Bearer {self.token()}"}
        h.update(headers or {})
        req = urllib.request.Request(url, data=body, headers=h, method=method)
        with urllib.request.urlopen(req, timeout=600) as r:
            payload = r.read()
        return payload if raw else json.loads(payload or b"{}")

    # --- files ------------------------------------------------------------
    def list_folder(self, folder_id, page_size=50):
        q = urllib.parse.quote(f"'{folder_id}' in parents and trashed = false")
        fields = urllib.parse.quote("files(id,name,mimeType,size,createdTime,modifiedTime,"
                                    "appProperties,shortcutDetails,description)")
        url = f"{API}/files?q={q}&fields={fields}&pageSize={page_size}&orderBy=createdTime"
        return self._req(url).get("files", [])

    def get(self, file_id):
        fields = urllib.parse.quote("id,name,mimeType,size,createdTime,appProperties,"
                                    "parents,description")
        return self._req(f"{API}/files/{file_id}?fields={fields}")

    def download(self, file_id, dest, progress=None):
        url = f"{API}/files/{file_id}?alt=media"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.token()}"})
        total = 0
        with urllib.request.urlopen(req, timeout=3600) as r, open(dest, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                total += len(chunk)
                if progress and total % (64 << 20) < (1 << 20):
                    progress(total)
        return dest

    def set_app_properties(self, file_id, props):
        return self._req(f"{API}/files/{file_id}?fields=id,appProperties", method="PATCH",
                         body=json.dumps({"appProperties": props}).encode(),
                         headers={"Content-Type": "application/json"})

    def create_folder(self, name, parent=None):
        meta = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
        if parent:
            meta["parents"] = [parent]
        return self._req(f"{API}/files?fields=id,name", method="POST",
                         body=json.dumps(meta).encode(),
                         headers={"Content-Type": "application/json"})

    def put_text(self, name, text, parent, mime="application/json"):
        """Create or overwrite a small text file by name inside a folder."""
        q = urllib.parse.quote(f"'{parent}' in parents and name = '{name}' and trashed = false")
        found = self._req(f"{API}/files?q={q}&fields=files(id)&pageSize=1").get("files") or []
        data = text.encode("utf-8")
        if found:
            fid = found[0]["id"]
            self._req(f"{UPLOAD}/{fid}?uploadType=media", "PATCH", data,
                      {"Content-Type": mime})
            return fid
        meta = json.dumps({"name": name, "parents": [parent]}).encode()
        b = b"jantem-boundary"
        body = (b"--" + b + b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                + meta + b"\r\n--" + b + b"\r\nContent-Type: " + mime.encode()
                + b"\r\n\r\n" + data + b"\r\n--" + b + b"--")
        res = self._req(f"{UPLOAD}?uploadType=multipart&fields=id", "POST", body,
                        {"Content-Type": "multipart/related; boundary=jantem-boundary"})
        return res.get("id")

    def upload(self, path, parent, name=None, mime="video/mp4", description=None,
               progress=None):
        name = name or os.path.basename(path)
        size = os.path.getsize(path)
        meta = {"name": name, "parents": [parent]}
        if description:
            meta["description"] = description
        init = urllib.request.Request(
            f"{UPLOAD}?uploadType=resumable&fields=id,name,webViewLink",
            data=json.dumps(meta).encode(),
            headers={"Authorization": f"Bearer {self.token()}",
                     "Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Type": mime,
                     "X-Upload-Content-Length": str(size)},
            method="POST")
        with urllib.request.urlopen(init, timeout=120) as r:
            location = r.headers["Location"]
        chunk = 8 << 20
        sent = 0
        with open(path, "rb") as f:
            while sent < size:
                blob = f.read(chunk)
                end = sent + len(blob) - 1
                put = urllib.request.Request(
                    location, data=blob, method="PUT",
                    headers={"Content-Length": str(len(blob)),
                             "Content-Range": f"bytes {sent}-{end}/{size}"})
                try:
                    with urllib.request.urlopen(put, timeout=1800) as r:
                        body = r.read()
                except urllib.error.HTTPError as exc:
                    if exc.code == 308:      # chunk accepted, more to send
                        body = b"{}"
                    else:
                        raise
                sent = end + 1
                if progress:
                    progress(sent, size)
        try:
            return json.loads(body or b"{}")
        except ValueError:
            return {"name": name}
