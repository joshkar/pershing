<?php
/**
 * api/clone_v2.php — kicks off and tracks an adaptive (Loom-backed) capture.
 *
 * All actions require authentication.
 *
 *   POST  action=start&slug=…&url=…
 *             &capture_endpoint=…[&title=…][&allow_host[]=…]
 *                                     → spawn the adapter subprocess detached;
 *                                       reply with {run_dir,pid}
 *   GET   action=status&slug=…        → current state + log tails + result
 *   POST  action=cancel&slug=…        → SIGTERM the subprocess
 *
 * The heavy lifting (Loom capture + snapshot + verify + form rewrite) is
 * done by the Python adapter at pershing-web/adapter/ — this file is the
 * thin HTTP shell the panel talks to.
 */

ob_start();

require_once __DIR__ . '/../auth.php';
require_once __DIR__ . '/../lib/cloner.php';   // for cloner_valid_slug()
require_once __DIR__ . '/../lib/store.php';
require_once __DIR__ . '/../lib/adaptive.php';

auth_boot();
header('Content-Type: application/json');

if (auth_user() === null) {
    http_response_code(401);
    echo json_encode(['ok' => false, 'error' => 'Not authenticated.']);
    exit;
}

$targets_root = realpath(__DIR__ . '/..') . '/targets';

function reply(int $code, array $payload): void {
    while (ob_get_level()) ob_end_clean();
    http_response_code($code);
    echo json_encode($payload);
    exit;
}

$action = $_REQUEST['action'] ?? '';

/* ------------------------------------------------------------------ *
 *  start — spawn adaptive capture in the background
 * ------------------------------------------------------------------ */
if ($action === 'start' && $_SERVER['REQUEST_METHOD'] === 'POST') {
    $url  = trim((string) ($_POST['url']  ?? ''));
    $slug = strtolower(trim((string) ($_POST['slug'] ?? '')));

    if ($url === '' || !filter_var($url, FILTER_VALIDATE_URL)) {
        reply(400, ['ok' => false, 'error' => 'Please enter a valid URL.']);
    }
    $scheme = strtolower((string) parse_url($url, PHP_URL_SCHEME));
    if ($scheme !== 'http' && $scheme !== 'https') {
        reply(400, ['ok' => false, 'error' => 'URL scheme must be http or https.']);
    }
    if ($slug === '') {
        do { $slug = cloner_new_slug(); } while (is_dir("$targets_root/$slug"));
    } elseif (!cloner_valid_slug($slug)) {
        reply(400, ['ok' => false, 'error' => 'Slug must be 1–32 chars, lowercase letters/digits/dashes/underscores, and not a reserved word.']);
    } elseif (is_dir("$targets_root/$slug")) {
        reply(409, ['ok' => false, 'error' => 'A target with that slug already exists.']);
    }

    // Build the capture endpoint from this request's host so rewritten forms
    // post back to this Pershing instance.
    $is_https = (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off')
              || (($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https')
              || (($_SERVER['REQUEST_SCHEME'] ?? '') === 'https');
    $proto  = $is_https ? 'https' : 'http';
    $host   = (string) ($_SERVER['HTTP_HOST'] ?? 'localhost');
    $capture_endpoint = "{$proto}://{$host}/api/capture.php?slug=" . urlencode($slug) . "&kind=cred";

    $title_raw = trim((string) ($_POST['title'] ?? ''));
    $title     = $title_raw === '' ? null : mb_substr($title_raw, 0, 120);

    $extra_hosts = [];
    foreach ((array) ($_POST['allow_host'] ?? []) as $h) {
        $h = strtolower(trim((string) $h));
        if ($h !== '' && preg_match('/^[a-z0-9.-]+$/', $h)) $extra_hosts[] = $h;
    }

    $target_dir = "$targets_root/$slug";
    $started    = adaptive_start([
        'slug'             => $slug,
        'url'              => $url,
        'out_dir'          => $target_dir,
        'capture_endpoint' => $capture_endpoint,
        'title'            => $title,
        'extra_hosts'      => $extra_hosts,
    ]);
    if (!$started['ok']) {
        reply(500, ['ok' => false, 'error' => $started['error'] ?? 'start failed']);
    }

    // Reserve a DB row so the target shows up in the list immediately with
    // state=pending; the finish-up step below will fill in render_mode when
    // the subprocess is done. We keep mode='adaptive' so the router knows how
    // to serve it (see Phase 3).
    $target_host = (string) parse_url($url, PHP_URL_HOST);
    store_target_create($slug, $url, $target_host, [], [], 'loom', '', 'adaptive');

    reply(200, [
        'ok'     => true,
        'slug'   => $slug,
        'pid'    => $started['pid'] ?? null,
        'state'  => 'pending',
        'poll'   => "/api/clone_v2.php?action=status&slug=" . urlencode($slug),
        'cancel' => "/api/clone_v2.php?action=cancel&slug=" . urlencode($slug),
    ]);
}

/* ------------------------------------------------------------------ *
 *  status — poll a run in flight
 * ------------------------------------------------------------------ */
if ($action === 'status' && $_SERVER['REQUEST_METHOD'] === 'GET') {
    $slug = strtolower(trim((string) ($_GET['slug'] ?? '')));
    if ($slug === '' || !cloner_valid_slug($slug)) {
        reply(400, ['ok' => false, 'error' => 'Missing or invalid slug.']);
    }
    $target_dir = "$targets_root/$slug";
    if (!is_dir($target_dir)) {
        reply(404, ['ok' => false, 'error' => 'No such target.']);
    }
    $status = adaptive_status($target_dir);

    // If the run just landed, mirror the result into the DB so the target list
    // sees it as a finished target rather than a shell.
    if (($status['state'] ?? '') === 'done' && isset($status['result'])) {
        $result = $status['result'];
        $derived       = (bool) ($result['derived'] ?? false);
        $zero_external = (bool) ($result['zero_external'] ?? false);
        $meta_update = [
            'render_mode' => $derived ? 'loom-derived' : 'loom',
        ];
        // Keep DB in sync with meta.json — store.php's update is tolerant of
        // columns the row doesn't have, so we only touch render_mode.
        store_target_update($slug, $meta_update);
        $status['derived']       = $derived;
        $status['zero_external'] = $zero_external;
    }
    reply(200, ['ok' => true, 'slug' => $slug] + $status);
}

/* ------------------------------------------------------------------ *
 *  cancel — SIGTERM the subprocess
 * ------------------------------------------------------------------ */
if ($action === 'cancel' && $_SERVER['REQUEST_METHOD'] === 'POST') {
    $slug = strtolower(trim((string) ($_POST['slug'] ?? '')));
    if ($slug === '' || !cloner_valid_slug($slug)) {
        reply(400, ['ok' => false, 'error' => 'Missing or invalid slug.']);
    }
    $target_dir = "$targets_root/$slug";
    if (!is_dir($target_dir)) {
        reply(404, ['ok' => false, 'error' => 'No such target.']);
    }
    $ok = adaptive_cancel($target_dir);
    reply(200, ['ok' => $ok, 'state' => 'cancelled']);
}

reply(400, ['ok' => false, 'error' => 'Unknown action.']);
