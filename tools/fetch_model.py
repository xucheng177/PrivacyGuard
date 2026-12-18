"""Download the optional third-party pose model used by PrivacyGuard.

The model is NOT distributed in this repository and is NOT covered by this
project's MIT license. It is fetched from Ultralytics' official assets release;
review the upstream license before using or redistributing it.
"""
import hashlib, json, pathlib, sys, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS_API = 'https://api.github.com/repos/ultralytics/assets/releases/tags/v8.3.0'
NAME = 'yolo11n-pose.onnx'
EXPECTED_SHA256 = '93e2866b0ce678f99b4dd88af0c12e9ea2edf079a361dc2ecbc6226b77ff6408'


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def main():
    out = ROOT / 'models' / NAME
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists() and out.stat().st_size > 1_000_000:
        digest = sha256(out)
        print('already exists:', out.name, out.stat().st_size)
        print('sha256', digest)
        if digest != EXPECTED_SHA256:
            print('ERROR: existing model hash does not match the expected asset; remove it and retry.')
            return 1
        return 0
    req = urllib.request.Request(ASSETS_API, headers={'User-Agent': 'PrivacyGuard-setup'})
    with urllib.request.urlopen(req, timeout=60) as r:
        release = json.load(r)
    asset = next(a for a in release['assets'] if a['name'] == NAME)
    print('downloading', asset['browser_download_url'], asset['size'])
    tmp = out.with_suffix('.part')
    try:
        with urllib.request.urlopen(urllib.request.Request(asset['browser_download_url'], headers={'User-Agent': 'PrivacyGuard-setup'}), timeout=180) as r, open(tmp, 'wb') as f:
            while True:
                chunk = r.read(1024 * 256)
                if not chunk:
                    break
                f.write(chunk)
        digest = sha256(tmp)
        if digest != EXPECTED_SHA256:
            print('ERROR: downloaded model hash mismatch:', digest)
            return 1
        tmp.replace(out)
    finally:
        if tmp.exists():
            tmp.unlink()
    print('saved', out.name, out.stat().st_size)
    print('sha256', EXPECTED_SHA256)
    return 0


if __name__ == '__main__':
    sys.exit(main())
