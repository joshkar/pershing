<?php
/**
 * router.php — front-controller that lets cloned targets live at clean
 * top-level paths instead of `targets/<slug>/index.html`.
 *
 *   /                     → index.php (panel or login redirect)
 *   /<slug>               → targets/<slug>/index.html
 *   /<slug>/              → targets/<slug>/index.html
 *   /<slug>/assets/<f>    → targets/<slug>/assets/<f>   (whitelisted)
 *   /<known panel file>   → served normally by the web server
 *   anything else         → 404
 *
 * The router never serves a target's captures/, audio/, result.txt, or
 * meta.json — those are operator-only and stay behind the panel.
 *
 * Usage:
 *   - PHP built-in dev server:  php -S host:port -t pershing-web/ router.php
 *     (run-local.php passes this in.)
 *   - Apache:                   .htaccess rewrites unknown paths to router.php
 *   - Nginx:                    try_files $uri $uri/ /router.php;
 */

require_once __DIR__ . '/lib/cloner.php';
require_once __DIR__ . '/lib/store.php';

$docroot      = __DIR__;
$targets_root = $docroot . '/targets';

$path = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?? '/';
$path = '/' . ltrim($path, '/');

/* ------------------------------------------------------------------ *
 *  1.  Existing files — let the server / built-in handler serve them.
 * ------------------------------------------------------------------ */

$abs = realpath($docroot . $path);
if ($abs !== false
    && str_starts_with($abs, $docroot . DIRECTORY_SEPARATOR)
    && is_file($abs)
    && !str_starts_with($abs, $docroot . DIRECTORY_SEPARATOR . 'data' . DIRECTORY_SEPARATOR)
) {
    // Built-in PHP server: returning false means "serve the static file".
    if (PHP_SAPI === 'cli-server') return false;

    // Apache/Nginx fallback: stream it ourselves with a sensible MIME.
    router_serve_file($abs);
    exit;
}

/* ------------------------------------------------------------------ *
 *  2.  Bare root — defer to index.php.
 * ------------------------------------------------------------------ */

if ($path === '/' || $path === '') {
    require $docroot . '/index.php';
    exit;
}

/* ------------------------------------------------------------------ *
 *  3.  /<slug>  or  /<slug>/<sub-path>   →  cloned target.
 * ------------------------------------------------------------------ */

$parts = array_values(array_filter(explode('/', $path), fn($p) => $p !== ''));
$slug  = strtolower($parts[0] ?? '');
$rest  = array_slice($parts, 1);

if ($slug !== '' && cloner_valid_slug($slug)) {
    // Check if this is a proxy-mode target
    if (count($rest) >= 1 && $rest[0] === 'proxy') {
        $target = store_target_get($slug);
        if ($target !== null && ($target['mode'] ?? 'clone') === 'proxy') {
            require_once __DIR__ . '/lib/proxy.php';
            $sub_path = implode('/', array_slice($rest, 1));
            proxy_handle($slug, $sub_path, $target);
            exit;
        }
    }

    // For proxy-mode targets, bare /<slug> redirects to /<slug>/proxy/
    $target_check = store_target_get($slug);
    if ($target_check !== null && ($target_check['mode'] ?? 'clone') === 'proxy') {
        if (count($rest) === 0) {
            header('Location: /' . $slug . '/proxy/', true, 302);
            exit;
        }
    }

    $target_dir = $targets_root . '/' . $slug;
    if (is_dir($target_dir)) {
        $mode = $target_check['mode'] ?? ($target_check ? 'clone' : null);
        if ($mode === null) {
            // DB row not yet in cache — try once more now that we know the dir exists.
            $target_check = store_target_get($slug);
            $mode = $target_check['mode'] ?? 'clone';
        }

        // ── Adaptive mode — reverse-proxy to the target's pywb snapshot server ──
        if ($mode === 'adaptive') {
            require_once __DIR__ . '/lib/adaptive_serve.php';
            router_handle_adaptive($slug, $target_dir, $rest, $path);
            exit;
        }

        // ── Legacy static clone ──
        // /<slug>  or  /<slug>/  →  index.html
        if (count($rest) === 0) {
            $index = $target_dir . '/index.html';
            if (is_file($index)) {
                router_serve_file($index);
                exit;
            }
        }

        // /<slug>/assets/<file>  →  the cloned page's downloaded assets.
        if (count($rest) >= 2 && $rest[0] === 'assets') {
            $sub      = implode('/', array_slice($rest, 1));
            $asset    = $target_dir . '/assets/' . $sub;
            $real     = realpath($asset);
            $expected = realpath($target_dir . '/assets');
            if ($real !== false
                && $expected !== false
                && str_starts_with($real, $expected . DIRECTORY_SEPARATOR)
                && is_file($real)
            ) {
                router_serve_file($real);
                exit;
            }
        }

        // captures/, audio/, result.txt, meta.json — operator-only.
        // Anything else under /<slug>/ → 404.
        http_response_code(404);
        exit;
    }
}

/* ------------------------------------------------------------------ *
 *  4.  Nothing matched.
 * ------------------------------------------------------------------ */

http_response_code(404);
echo "404 Not Found";
exit;


/* ------------------------------------------------------------------ *
 *  Helpers
 * ------------------------------------------------------------------ */

/** Stream a file with a content-type chosen by extension. */
function router_serve_file(string $path): void {
    $ext  = strtolower(pathinfo($path, PATHINFO_EXTENSION));
    $mime = router_mime_for($ext);
    header('Content-Type: ' . $mime);
    header('Content-Length: ' . filesize($path));
    header('X-Content-Type-Options: nosniff');
    readfile($path);
}

/**
 * Reverse-proxy everything under /<slug>/ to the target's pywb snapshot server.
 *
 * pywb is started lazily (first-visitor trigger); if it isn't up yet we wait
 * briefly, otherwise return 503. The source URL from meta.json decides what
 * archived entry we ask pywb to replay:
 *
 *   `/<slug>/`                      → pywb `/` (Loom's synthesized index +
 *                                    iframe into the archived page)
 *   `/<slug>/snapshot/mp_/<u>/x`    → pywb `/snapshot/mp_/<u>/x`  (iframe +
 *                                    rewritten in-page URLs come back here)
 *   `/<slug>/<extra>`               → pywb `/snapshot/mp_/<source_url>/<extra>`
 *
 * The request method, body, and a safe subset of headers are forwarded. The
 * response is streamed back — we never buffer the whole body.
 */
function router_handle_adaptive(string $slug, string $target_dir, array $rest, string $path): void {
    $started = adaptive_pywb_ensure($target_dir);
    if ($started === null) {
        http_response_code(503);
        header('Content-Type: text/plain; charset=utf-8');
        echo "Snapshot server for '$slug' failed to start. Check the panel.";
        return;
    }
    [$port, $pid] = $started;

    $sub_path = implode('/', $rest);
    // Use the parsed path, not raw REQUEST_URI, so a query string like
    // `?foo=bar/` doesn't look like a trailing slash on the URL itself.
    $trailing_slash = str_ends_with($path, '/');

    $info = adaptive_snapshot_info($target_dir);   // null guarded by ensure()
    $source_url = $info['source_url'] ?? '';

    // Decide the upstream path on pywb.
    if ($sub_path === '') {
        $upstream_path = '/';
    } elseif (str_starts_with($sub_path, 'snapshot/')) {
        $upstream_path = '/' . $sub_path . ($trailing_slash ? '/' : '');
    } else {
        // Treat anything else as a sub-resource of the captured page.
        $sep = str_ends_with($source_url, '/') ? '' : '/';
        $upstream_path = '/snapshot/mp_/' . $source_url . $sep . $sub_path . ($trailing_slash ? '/' : '');
    }
    $qs = $_SERVER['QUERY_STRING'] ?? '';
    if ($qs !== '') $upstream_path .= '?' . $qs;

    $upstream_url = "http://127.0.0.1:$port" . $upstream_path;

    // Collect headers worth forwarding. Skip ones cURL will rebuild for us.
    // Also drop panel-origin auth/cookies so they can't leak to pywb when the
    // operator browses the snapshot from the same browser as the panel.
    $skip = ['host', 'content-length', 'connection', 'proxy-authorization',
             'proxy-connection', 'transfer-encoding', 'expect', 'te', 'upgrade',
             'authorization', 'cookie'];
    $fwd_headers = [];
    foreach (getallheaders() ?: [] as $name => $value) {
        if (in_array(strtolower($name), $skip, true)) continue;
        $fwd_headers[] = $name . ': ' . $value;
    }
    $fwd_headers[] = 'X-Forwarded-For: ' . ($_SERVER['REMOTE_ADDR'] ?? '127.0.0.1');
    $fwd_headers[] = 'X-Pershing-Slug: ' . $slug;

    $ch = curl_init($upstream_url);
    $method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
    curl_setopt_array($ch, [
        CURLOPT_CUSTOMREQUEST  => $method,
        CURLOPT_HTTPHEADER     => $fwd_headers,
        CURLOPT_FOLLOWLOCATION => false,
        CURLOPT_HEADER         => false,
        CURLOPT_TIMEOUT        => 60,
        CURLOPT_CONNECTTIMEOUT => 5,
        CURLOPT_RETURNTRANSFER => false,
        CURLOPT_WRITEFUNCTION  => function ($_, $chunk) {
            echo $chunk;
            @ob_flush(); @flush();
            return strlen($chunk);
        },
        CURLOPT_HEADERFUNCTION => function ($_, $header) {
            // Pass response headers through, skipping hop-by-hop + encoding
            // transforms cURL has already resolved for us.
            $trim = trim($header);
            if ($trim === '') return strlen($header);
            if (stripos($trim, 'HTTP/') === 0) {
                // status line — PHP applies the response code separately
                return strlen($header);
            }
            $lc = strtolower(explode(':', $trim, 2)[0] ?? '');
            $skip_resp = ['transfer-encoding', 'content-encoding', 'content-length',
                          'connection', 'keep-alive', 'strict-transport-security'];
            if (in_array($lc, $skip_resp, true)) return strlen($header);
            header($trim, false);
            return strlen($header);
        },
    ]);
    if (in_array($method, ['POST','PUT','PATCH','DELETE'], true)) {
        $body = file_get_contents('php://input') ?: '';
        curl_setopt($ch, CURLOPT_POSTFIELDS, $body);
    }

    // Disable PHP output buffering so the stream flushes to the client as pywb
    // writes it. Needed for SSE / large pages.
    while (ob_get_level()) ob_end_clean();

    $ok = curl_exec($ch);
    if ($ok === false) {
        http_response_code(502);
        header('Content-Type: text/plain; charset=utf-8');
        echo "Snapshot server upstream error: " . curl_error($ch);
    } else {
        http_response_code((int) curl_getinfo($ch, CURLINFO_HTTP_CODE) ?: 502);
    }
    curl_close($ch);
}

function router_mime_for(string $ext): string {
    static $map = [
        'html' => 'text/html; charset=utf-8',
        'htm'  => 'text/html; charset=utf-8',
        'css'  => 'text/css; charset=utf-8',
        'js'   => 'application/javascript; charset=utf-8',
        'mjs'  => 'application/javascript; charset=utf-8',
        'json' => 'application/json; charset=utf-8',
        'svg'  => 'image/svg+xml',
        'png'  => 'image/png',
        'jpg'  => 'image/jpeg',
        'jpeg' => 'image/jpeg',
        'gif'  => 'image/gif',
        'webp' => 'image/webp',
        'avif' => 'image/avif',
        'ico'  => 'image/x-icon',
        'woff' => 'font/woff',
        'woff2'=> 'font/woff2',
        'ttf'  => 'font/ttf',
        'otf'  => 'font/otf',
        'eot'  => 'application/vnd.ms-fontobject',
        'txt'  => 'text/plain; charset=utf-8',
    ];
    return $map[$ext] ?? 'application/octet-stream';
}
