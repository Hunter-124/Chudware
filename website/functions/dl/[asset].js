/**
 * Stable download links for the latest Chudware release.
 *
 *   /dl/windows          Windows installer (Inno Setup .exe)
 *   /dl/windows-msi      Windows .msi
 *   /dl/linux-deb        Debian / Ubuntu package
 *   /dl/linux-rpm        Fedora / RHEL / openSUSE package
 *   /dl/linux-appimage   portable AppImage
 *   /dl/latest.json      version, release page and each file's name, size and link
 *
 * Release file names carry the version, so a static page cannot link to them directly.
 * This reads GitHub's "latest release" (stable releases only; prereleases are never
 * latest), caches it at the edge for ten minutes, and redirects to the file on GitHub's
 * download CDN. If GitHub cannot be reached it falls back to the release page.
 */

const REPO = 'Hunter-124/Chudware';
const RELEASE_PAGE = `https://github.com/${REPO}/releases/latest`;
const API = `https://api.github.com/repos/${REPO}/releases/latest`;
const CACHE_SECONDS = 600;

// One entry per stable link; each pattern matches exactly one asset name.
const ASSETS = {
  windows: { label: 'Windows installer', pattern: /^Chudware-Setup-.+-x86_64\.exe$/ },
  'windows-msi': { label: 'Windows MSI', pattern: /^Chudware-.+-x86_64\.msi$/ },
  'linux-deb': { label: 'Linux .deb', pattern: /^chudware_.+_amd64\.deb$/ },
  'linux-rpm': { label: 'Linux .rpm', pattern: /^chudware-.+\.x86_64\.rpm$/ },
  'linux-appimage': { label: 'Linux AppImage', pattern: /^Chudware-.+-linux-x86_64\.AppImage$/ },
};

async function latestRelease(context) {
  const cache = caches.default;
  const key = new Request(API);
  const hit = await cache.match(key);
  if (hit) return hit.json();
  const response = await fetch(API, {
    headers: { Accept: 'application/vnd.github+json', 'User-Agent': 'chudware.com-downloads' },
  });
  if (!response.ok) throw new Error(`GitHub answered ${response.status}`);
  const release = await response.json();
  const summary = {
    version: String(release.tag_name || '').replace(/^v/, ''),
    published: release.published_at,
    page: release.html_url || RELEASE_PAGE,
    files: {},
  };
  for (const [id, { label, pattern }] of Object.entries(ASSETS)) {
    const asset = (release.assets || []).find((a) => pattern.test(a.name));
    if (asset) {
      summary.files[id] = { label, name: asset.name, size: asset.size, url: asset.browser_download_url };
    }
  }
  const body = JSON.stringify(summary);
  context.waitUntil(cache.put(key, new Response(body, {
    headers: { 'Content-Type': 'application/json', 'Cache-Control': `public, max-age=${CACHE_SECONDS}` },
  })));
  return summary;
}

export async function onRequestGet(context) {
  const asset = String(context.params.asset || '');
  let release;
  try {
    release = await latestRelease(context);
  } catch {
    release = null;
  }
  if (asset === 'latest.json') {
    if (!release) return new Response('{"error":"release information unavailable"}', { status: 503, headers: { 'Content-Type': 'application/json' } });
    return new Response(JSON.stringify(release), {
      headers: { 'Content-Type': 'application/json', 'Cache-Control': `public, max-age=${CACHE_SECONDS}` },
    });
  }
  if (!(asset in ASSETS)) return new Response('Not found', { status: 404 });
  const file = release && release.files[asset];
  return Response.redirect(file ? file.url : RELEASE_PAGE, 302);
}
