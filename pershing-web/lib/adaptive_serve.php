<?php
/**
 * lib/adaptive_serve.php — lazy pywb process manager for adaptive targets.
 *
 * Adaptive targets serve their snapshot through pywb (bundled with Loom), one
 * process per target. The first incoming request for `/<slug>/…` starts the
 * pywb process in the background, writes its port + pid to
 * `targets/<slug>/_pywb/`, waits briefly for it to come up, then reverse-
 * proxies the request. Subsequent requests reuse the same process.
 *
 * Separating this from lib/adaptive.php keeps capture and serve boundaries
 * clear — nothing here spawns Loom; nothing in adaptive.php talks to pywb.
 *
 * All paths and ports are per-target. Nothing crosses the trust boundary of
 * one operator / one host.
 */

require_once __DIR__ . '/adaptive.php';   // for adaptive_resolve_python()

const ADAPTIVE_PYWB_SUBDIR    = '_pywb';
const ADAPTIVE_PYWB_BOOT_MS   = 8000;
const ADAPTIVE_PYWB_POLL_MS   = 100;
const ADAPTIVE_PYWB_PORT_MIN  = 44001;
const ADAPTIVE_PYWB_PORT_MAX  = 45000;

/* ------------------------------------------------------------------ *
 *  Port allocation
 * ------------------------------------------------------------------ */

/** Grab any port in the pywb range that nothing is currently listening on. */
function adaptive_free_port(): int {
    for ($i = 0; $i < 40; $i++) {
        $port = random_int(ADAPTIVE_PYWB_PORT_MIN, ADAPTIVE_PYWB_PORT_MAX);
        $sock = @fsockopen('127.0.0.1', $port, $errno, $errstr, 0.1);
        if ($sock === false) return $port;   // nothing answering → free
        fclose($sock);
    }
    // Fallback: let the OS pick.
    $sock = socket_create(AF_INET, SOCK_STREAM, SOL_TCP);
    socket_bind($sock, '127.0.0.1', 0);
    socket_getsockname($sock, $addr, $port);
    socket_close($sock);
    return (int) $port;
}

/* ------------------------------------------------------------------ *
 *  State on disk
 * ------------------------------------------------------------------ */

function adaptive_pywb_dir(string $target_dir): string {
    return $target_dir . '/' . ADAPTIVE_PYWB_SUBDIR;
}

/** Returns [port, pid] or [null, null] if nothing recorded. */
function adaptive_pywb_read_state(string $target_dir): array {
    $dir = adaptive_pywb_dir($target_dir);
    $port_f = $dir . '/port';
    $pid_f  = $dir . '/pid';
    $port = is_file($port_f) ? (int) trim((string) @file_get_contents($port_f)) : null;
    $pid  = is_file($pid_f)  ? (int) trim((string) @file_get_contents($pid_f))  : null;
    return [$port, $pid];
}

function adaptive_pywb_alive(?int $pid, ?int $port): bool {
    if (!$pid || !$port) return false;
    if (!@posix_kill($pid, 0)) return false;   // no such process
    $sock = @fsockopen('127.0.0.1', $port, $e, $es, 0.2);
    if ($sock === false) return false;
    fclose($sock);
    return true;
}

/* ------------------------------------------------------------------ *
 *  Snapshot discovery
 * ------------------------------------------------------------------ */

/**
 * For an adaptive target, find the Loom snapshot root pywb should serve.
 * Reads `targets/<slug>/meta.json` which the adapter wrote on completion.
 * Returns ['root' => Path, 'source_url' => str] or null.
 */
function adaptive_snapshot_info(string $target_dir): ?array {
    $meta_path = $target_dir . '/meta.json';
    if (!is_file($meta_path)) return null;
    $meta = json_decode((string) @file_get_contents($meta_path), true);
    if (!is_array($meta)) return null;
    $snap = $meta['loom_snapshot'] ?? null;
    if (!is_array($snap)) return null;
    $root = $snap['snapshot_dir'] ?? null;
    if (!is_string($root) || $root === '') return null;
    // meta.json stores relative paths; resolve against the target dir.
    if ($root[0] !== '/') $root = $target_dir . '/' . $root;
    if (!is_dir($root)) return null;
    return ['root' => $root, 'source_url' => (string) ($meta['source_url'] ?? '')];
}

/* ------------------------------------------------------------------ *
 *  Start / ensure
 * ------------------------------------------------------------------ */

/**
 * Ensure a pywb process is up for this target. Returns [port, pid] or null
 * on failure. Idempotent: if an alive process is already recorded, uses it.
 */
function adaptive_pywb_ensure(string $target_dir): ?array {
    [$port, $pid] = adaptive_pywb_read_state($target_dir);
    if (adaptive_pywb_alive($pid, $port)) return [$port, $pid];

    $info = adaptive_snapshot_info($target_dir);
    if ($info === null) return null;

    $python = adaptive_resolve_python();
    if ($python === null) return null;

    $pywb_dir = adaptive_pywb_dir($target_dir);
    @mkdir($pywb_dir, 0755, true);

    // Guard against two concurrent first-hits racing to start pywb: whoever
    // takes the lock starts; the loser re-reads state after the leader writes
    // port+pid and uses that. Blocking is fine — starting pywb is a few ms.
    $lock = @fopen($pywb_dir . '/start.lock', 'c+');
    if ($lock && flock($lock, LOCK_EX)) {
        [$port2, $pid2] = adaptive_pywb_read_state($target_dir);
        if (adaptive_pywb_alive($pid2, $port2)) {
            flock($lock, LOCK_UN); fclose($lock);
            return [$port2, $pid2];
        }
    }

    $new_port = adaptive_free_port();
    // Reuse Loom's own entry point so collection layout + config match the
    // builder exactly.
    $cmd = sprintf(
        'nohup %s -m loom.snapshot._serve_main %s 127.0.0.1 %d > %s 2> %s & echo $!',
        escapeshellarg($python),
        escapeshellarg($info['root']),
        $new_port,
        escapeshellarg($pywb_dir . '/stdout.log'),
        escapeshellarg($pywb_dir . '/stderr.log'),
    );
    $output = [];
    exec('/bin/sh -c ' . escapeshellarg($cmd), $output);
    $new_pid = isset($output[0]) ? (int) trim((string) $output[0]) : 0;
    if ($new_pid <= 0) {
        if (isset($lock) && $lock) { flock($lock, LOCK_UN); fclose($lock); }
        return null;
    }

    @file_put_contents($pywb_dir . '/port', (string) $new_port);
    @file_put_contents($pywb_dir . '/pid',  (string) $new_pid);
    if (isset($lock) && $lock) { flock($lock, LOCK_UN); fclose($lock); }

    // Wait for pywb to accept connections.
    $deadline_us = (int) (microtime(true) * 1000) + ADAPTIVE_PYWB_BOOT_MS;
    while ((int) (microtime(true) * 1000) < $deadline_us) {
        if (adaptive_pywb_alive($new_pid, $new_port)) {
            return [$new_port, $new_pid];
        }
        usleep(ADAPTIVE_PYWB_POLL_MS * 1000);
    }
    return null;   // didn't come up in time
}

function adaptive_pywb_stop(string $target_dir): bool {
    [$port, $pid] = adaptive_pywb_read_state($target_dir);
    if (!$pid) return false;
    @posix_kill($pid, SIGTERM);
    @unlink(adaptive_pywb_dir($target_dir) . '/pid');
    return true;
}
