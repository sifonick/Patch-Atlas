# Publishing Patch Atlas map files

GitHub is the source of truth. Pages publishes the Road Editor and the
legacy browser paths still needed on that host: road/building/label data,
Nasdara's elevation, and the existing paper, hillshade and elevation
metadata/full images. It does not publish the atlas, non-Nasdara terrain
pyramids, tree/object exports or Object Finder. The files are **not removed
from Git**. Keep new live map tiles on a tested, versioned CDN URL and
verify paths and CORS from the website before changing any map settings.
The package check fails before upload at 975 MB (uncompressed tar).
Pull requests can check the package; publication is restricted to main.

## A single large file or map pack

- **Downloads over 1 GB but under 2 GiB:** attach the finished pack to a
  GitHub Release, not a commit or the Pages build directory. From a PC
  signed into the GitHub CLI, upload to an existing release with
  `gh release upload TAG "C:\path\map-pack.zip" --repo sifonick/Patch-Atlas`.
  Use a versioned filename and publish a SHA-256 checksum alongside it.
  Use the release's download link for people, not as a tile URL in Bubble.
- **Downloads at or above 2 GiB, or large assets a browser needs to
  fetch directly:** use S3-compatible object storage such as Cloudflare
  R2. Configure an `rclone` R2 remote and use multipart uploads (rclone
  selects these automatically). For example, using a scoped writer on
  the publishing PC: `rclone copyto "C:\path\map-pack.zip" "pa-r2:BUCKET/releases/VERSION/map-pack.zip" --immutable --progress`.
  Keep write credentials off Bubble and out of Git. Verify the file size,
  checksum and download from the intended endpoint before sharing it.
  Use a dedicated public asset endpoint only for intentionally public
  assets, or signed URLs for private files. R2 Standard storage and requests
  can incur charges after the free allowances.
- **Interactive maps:** keep XYZ tiles or partitioned datasets where the
  viewer can request individual pieces. Do not make visitors fetch a
  gigabyte of JSON or a full ZIP to open the map.

References: [Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits),
[GitHub Releases limits](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases#storage-and-bandwidth-quotas),
[R2 multipart uploads](https://developers.cloudflare.com/r2/objects/upload-objects/).
