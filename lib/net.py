"""HTTP download of Adobe Connect recordings (and slide sources), with the
sibling project's battle-tested hardening:

  - URL shape: https://<server>/<recording-id>/ -> the zip at
    https://<server>/<recording-id>/output/<recording-id>.zip?download=zip
  - atomic writes (.part + os.replace) - a killed download never leaves a
    half zip that a later run mistakes for a good one
  - login-page detection: a server that answers with HTML instead of a zip
    is reported as such (Connect servers redirect to a login page when the
    recording requires a session), with the exact fix printed
  - BREEZESESSION cookie passthrough (--cookie) for login-walled servers
  - TLS fallback (--insecure): many university servers run ancient TLS;
    a context with CERT_NONE + SECLEVEL=0 + TLSv1 minimum connects to them

Only stdlib, like every other module in lib/.
"""
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "connect2mp4/0.1"


class DownloadError(RuntimeError):
    """A download failed for a reason we can explain to the user."""


class TLSError(DownloadError):
    """Certificate problem the user did not allow us to skip."""


def ssl_context(insecure=False):
    ctx = ssl.create_default_context()
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.minimum_version = ssl.TLSVersion.TLSv1
            ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
        except Exception:  # noqa: BLE001
            pass
    return ctx


def recording_zip_url(recording_url):
    """https://server/<id>/ -> (host, recording id, zip download url)."""
    u = urllib.parse.urlparse(recording_url)
    segments = [p for p in u.path.split("/") if p]
    if u.scheme not in ("http", "https") or not u.netloc or not segments:
        raise DownloadError(
            f"not a recording link: {recording_url}  (expected https://<server>/<recording-id>/)")
    rec_id = segments[0]
    host = f"{u.scheme}://{u.netloc}"
    return host, rec_id, f"{host}/{rec_id}/output/{rec_id}.zip?download=zip"


def is_url(target):
    return isinstance(target, str) and target.startswith(("http://", "https://"))


def fetch(url, dest, cookie=None, insecure=False, expect_zip=False,
          timeout=30, on_log=None, on_progress=None):
    """Download url -> dest atomically (.part + rename), with progress.

    expect_zip=True adds two guards: the first bytes must be a zip header
    (PK..) and the Content-Type must not be HTML - otherwise the server
    almost certainly answered with a login page, which is reported as the
    actionable error it is. Incomplete downloads (Content-Length mismatch)
    are an error, never a silent truncation.
    """
    log = on_log or (lambda msg: None)
    headers = {"User-Agent": USER_AGENT}
    if cookie:
        headers["Cookie"] = cookie
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    part = dest + ".part"
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context(insecure)) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            head = r.read(8)
            if expect_zip and (not head.startswith(b"PK") or "text/html" in ctype):
                raise DownloadError(
                    "server returned HTML (login page?) instead of a zip - the recording probably "
                    "requires a session. Download the zip in your browser and pass the file, or "
                    "retry with --cookie 'BREEZESESSION=...' copied from a logged-in request.")
            total = int(r.headers.get("Content-Length") or 0)
            done = len(head)
            with open(part, "wb") as f:
                f.write(head)
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if on_progress:
                        on_progress(done, total)
        if expect_zip and total and done != total:
            raise DownloadError(f"incomplete download ({done} of {total} bytes)")
        os.replace(part, dest)
        log(f"downloaded {os.path.getsize(dest):,} B -> {dest}")
        return dest
    except DownloadError:
        _cleanup(part)
        raise
    except (ssl.SSLError, urllib.error.URLError) as e:
        _cleanup(part)
        reason = getattr(e, "reason", e)
        if isinstance(reason, ssl.SSLError) or isinstance(e, ssl.SSLError):
            raise TLSError(
                f"TLS certificate problem ({reason}). Re-run with --insecure to skip verification.") from e
        raise DownloadError(f"download failed: {e}") from e
    except Exception as e:  # noqa: BLE001
        _cleanup(part)
        raise DownloadError(f"download failed: {e}") from e


def _cleanup(part):
    if os.path.exists(part):
        try:
            os.remove(part)
        except OSError:
            pass


def obtain_zip(target, work_dir, cookie=None, insecure=False, on_log=None, on_progress=None):
    """URL or local path -> local zip path. URLs are downloaded into
    work_dir and reused when already present (re-runs skip the download)."""
    if not is_url(target):
        return target
    host, rec_id, zip_url = recording_zip_url(target)
    zip_path = os.path.join(work_dir, f"{rec_id}.zip")
    if os.path.isfile(zip_path) and os.path.getsize(zip_path) > 0:
        if on_log:
            on_log(f"zip already present: {zip_path} (delete it to re-download)")
        return zip_path
    if on_log:
        on_log(f"downloading {zip_url}")
    try:
        return fetch(zip_url, zip_path, cookie=cookie, insecure=insecure,
                     expect_zip=True, on_log=on_log, on_progress=on_progress)
    except DownloadError as e:
        raise DownloadError(
            f"{e}\n  open {zip_url} in your browser, save the zip, then run: "
            f"connect2mp4.py render {zip_path} OUTPUT.mp4") from e
