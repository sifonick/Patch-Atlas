#!/usr/bin/env python3
"""Upload a map's private satellite imagery (made by install_map_pack.py --private-imagery)
to the Cloudflare R2 bucket behind the Patch Atlas map gateway (pa-map-session-gateway).

    python publish_private_imagery.py upload DIR
    python publish_private_imagery.py activate DIR --public-base URL --manifest maps/atlas/tile-manifest.json

DIR holds imagery.json, sat-v<version>-index.json and sat-v<version>-<n>.bin. "upload" puts
them in the bucket; "activate" (run once the install commit is on GitHub) points
imagery/registry.json at the new version, so the gateway only switches once every piece is
there. The registry also records the map's public tile layers (from the repo's tile manifest)
and URL (--public-base, the install commit's maps/atlas/ folder): the gateway redirects
requests for those layers there. The version before it is kept (to roll back by
editing the registry); older versions of that map are deleted.

The tiles are only served to signed-in team members while the map's dataset
(<key>.imagery.2d) has Private on in the owner dashboard's Content compliance tab.

Environment (GitHub repo secrets): R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY,
and optionally R2_BUCKET (default patch-atlas-team-nasdara). Needs boto3.
"""
import json
import os
import re
import sys
import time

REGISTRY = "imagery/registry.json"


def client():
    import boto3
    from botocore.config import Config
    acct = os.environ["R2_ACCOUNT_ID"].strip()
    if not re.fullmatch(r"[0-9a-f]{32}", acct):
        sys.exit("R2_ACCOUNT_ID should be the 32-character Cloudflare account id")
    return boto3.client("s3", endpoint_url=f"https://{acct}.r2.cloudflarestorage.com",
                        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"].strip(),
                        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"].strip(),
                        region_name="auto", config=Config(retries={"max_attempts": 6, "mode": "standard"}))


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["upload", "activate"])
    ap.add_argument("dir")
    ap.add_argument("--public-base", default="")
    ap.add_argument("--manifest", default="")
    a = ap.parse_args()
    d = a.dir
    meta = json.load(open(os.path.join(d, "imagery.json"), encoding="utf-8"))
    key, ver, bins = meta["key"], int(meta["version"]), int(meta["bins"])
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", key) or key == "nasdara" or bins < 1:
        sys.exit(f"Bad imagery.json: key {key!r}, bins {bins}")
    bucket = os.environ.get("R2_BUCKET", "").strip() or "patch-atlas-team-nasdara"
    s3 = client()
    pre = f"imagery/{key}/"
    if a.step == "upload":
        upload(s3, bucket, d, pre, ver, bins)
    else:
        activate(s3, bucket, meta, key, ver, bins, pre, a.public_base, a.manifest)


def upload(s3, bucket, d, pre, ver, bins):
    names = [f"sat-v{ver}-{n}.bin" for n in range(bins)] + [f"sat-v{ver}-index.json", "imagery.json"]
    for i, name in enumerate(names):
        path = os.path.join(d, name)
        dest = pre + (name if name != "imagery.json" else f"sat-v{ver}-imagery.json")
        ctype = "application/json" if name.endswith(".json") else "application/octet-stream"
        print(f"Uploading {dest} ({os.path.getsize(path) / 1024 ** 2:.1f} MB), {i + 1} of {len(names)}", flush=True)
        s3.upload_file(path, bucket, dest, ExtraArgs={"ContentType": ctype})
        head = s3.head_object(Bucket=bucket, Key=dest)
        if head["ContentLength"] != os.path.getsize(path):
            sys.exit(f"{dest}: R2 has {head['ContentLength']} bytes, expected {os.path.getsize(path)}")
    print("Uploaded. The map switches to it when the install is activated.")


def activate(s3, bucket, meta, key, ver, bins, pre, public_base, manifest):
    if not re.fullmatch(r"https://(cdn\.jsdelivr\.net/gh/sifonick/[A-Za-z0-9._-]+@[0-9a-f]{7,40}/|sifonick\.github\.io/[A-Za-z0-9._-]+/|raw\.githubusercontent\.com/sifonick/[A-Za-z0-9._-]+/[0-9a-f]{7,40}/)maps/atlas/", public_base):
        sys.exit(f"--public-base {public_base!r} isn't the repo's maps/atlas/ folder at a commit")
    layers = {}
    if manifest:
        entry = (json.load(open(manifest, encoding="utf-8")).get("maps") or {}).get(key) or {}
        for name, lay in (entry.get("layers") or {}).items():
            if name in ("sat", "privateSat") or not isinstance(lay, dict):
                continue
            t = lay.get("tileTemplate")
            if isinstance(t, str) and t.startswith(f"tiles/{key}/"):
                layers[name] = {k: lay[k] for k in ("tileTemplate", "maxZoom", "minZoom", "tileSize") if k in lay}
    try:
        reg = json.loads(s3.get_object(Bucket=bucket, Key=REGISTRY)["Body"].read())
    except s3.exceptions.NoSuchKey:
        reg = {"maps": {}}
    reg.setdefault("maps", {})
    prev = (reg["maps"].get(key) or {}).get("version")
    reg["maps"][key] = {"maxZoom": int(meta["maxZoom"]), "dataset": meta.get("dataset") or f"{key}.imagery.2d",
                        "version": ver, "bins": bins, "tiles": int(meta.get("tiles", 0)),
                        "previousVersion": prev, "updated": int(time.time()),
                        "publicBase": public_base, "layers": layers}
    s3.put_object(Bucket=bucket, Key=REGISTRY, Body=json.dumps(reg, indent=1).encode(),
                  ContentType="application/json")
    print(f"Registry: {key} now uses version {ver} (was {prev})")

    keep = {f"sat-v{ver}-", f"sat-v{prev}-"} if prev else {f"sat-v{ver}-"}
    old = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=pre):
        for o in page.get("Contents", []):
            if not any(o["Key"][len(pre):].startswith(k) for k in keep):
                old.append({"Key": o["Key"]})
    for i in range(0, len(old), 1000):
        s3.delete_objects(Bucket=bucket, Delete={"Objects": old[i:i + 1000], "Quiet": True})
    if old:
        print(f"Deleted {len(old)} files of older versions")
    print(f"Done: {meta.get('tiles')} tiles, zoom 0-{meta['maxZoom']}, dataset {reg['maps'][key]['dataset']}")


if __name__ == "__main__":
    main()
