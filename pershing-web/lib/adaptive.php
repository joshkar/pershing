<?php
/**
 * lib/adaptive.php — PHP-side wrapper around the Python adapter CLI.
 *
 * Spawns `python -m pershing_adapter clone ...` as a detached background
 * process, writes its state and output into `targets/<slug>/_run/`, and
 * exposes small helpers the API uses for status polling and cancellation.
 *
 * All the real work (Loom capture + snapshot + verify + form rewriting) lives
 * in the Python package at pershing-web/adapter/. This file is the glue.
 *
 * Layout per in-flight run:
 *
 *   targets/<slug>/_run/
 *     ├── state.txt       one word: pending | running | done | failed | cancelled
 *     ├── pid             the adapter subprocess PID while running
 *     ├── started_at      unix ts of spawn
 *     ├── finished_at     unix ts of completion (written at the end)
 *     ├── exit_code       integer exit from the adapter CLI
 *     ├── result.json     the adapter CLI's stdout JSON on success
 *     ├── stdout.log      full adapter stdout (JSON payload on success)
 *     └── stderr.log      full adapter stderr (JSON error object on failure)
 *
 * After `done`, the adapter has written `targets/<slug>/meta.json`, the Loom
 * snapshot dir, and optionally the WACZ. The router picks it up from there.
 *
 * Nothing here calls out to a third party — all local plumbing.
 */

const ADAPTIVE_CMD_TIMEOUT_SEC   = 300;    // per-run wall-clock budget
const ADAPTIVE_RUN_SUBDIR        = '_run';
const ADAPTIVE_DEFAULT_PYTHON    = '';      // empty → autodetect
const ADAPTIVE_DEFAULT_VENV_HINT = __DIR__ . '/../adapter/.venv/bin/python';

/* ------------------------------------------------------------------ *
 *  Discovery
 * ------------------------------------------------------------------ */

/** Return the Python interpreter the adapter should run under. Prefer the
 *  adapter's own venv (created by the install script); fall back to `python3`
 *  on PATH. Returning null means "we tried and found nothing usable". */
function adaptive_resolve_python(): ?string {
    $venv = realpath(ADAPTIVE_DEFAULT_VENV_HINT);
    if ($venv !== false && is_executable($venv)) return $venv;
    $path = trim((string) shell_exec('command -v python3 2>/dev/null'));
    if ($path !== '' && is_executable($path)) return $path;
    return null;
}

function adaptive_adapter_root(): string {
    return realpath(__DIR__ . '/../adapter') ?: __DIR__ . '/../adapter';
}

/* ------------------------------------------------------------------ *
 *  State
 * ------------------------------------------------------------------ */

function adaptive_run_dir(string $target_dir): string {
    return $target_dir . '/' . ADAPTIVE_RUN_SUBDIR;
}

function adaptive_write_state(string $run_dir, string $state): void {
    @file_put_contents($run_dir . '/state.txt', $state . "\n", LOCK_EX);
}

function adaptive_read_state(string $run_dir): string {
    if (!is_dir($run_dir)) return 'absent';
    $state = @file_get_contents($run_dir . '/state.txt');
    if ($state === false) return 'absent';
    return trim($state) ?: 'absent';
}

/* ------------------------------------------------------------------ *
 *  Start
 * ------------------------------------------------------------------ */

/**
 * Spawn the adapter CLI detached and return immediately.
 *
 * `subcommand` is either 'clone' (adaptive-only, no classification) or
 * 'agentic' (adapter classifies the root URL first and picks the mode).
 *
 * @param array{
 *   slug: string, url: string, out_dir: string, capture_endpoint: string,
 *   title?: ?string, extra_hosts?: list<string>, subcommand?: string
 * } $args
 * @return array{ok:bool, pid?:int, run_dir?:string, error?:string}
 */
function adaptive_start(array $args): array {
    $slug             = $args['slug'];
    $url              = $args['url'];
    $target_dir       = $args['out_dir'];
    $capture_endpoint = $args['capture_endpoint'];
    $title            = $args['title']       ?? null;
    $extra_hosts      = $args['extra_hosts'] ?? [];
    $subcommand       = $args['subcommand']  ?? 'clone';
    if (!in_array($subcommand, ['clone', 'agentic'], true)) {
        return ['ok' => false, 'error' => "unknown subcommand: {$subcommand}"];
    }

    $python = adaptive_resolve_python();
    if ($python === null) {
        return ['ok' => false, 'error' => 'No Python 3 interpreter found. Install the adapter under pershing-web/adapter/.venv/.'];
    }

    @mkdir($target_dir, 0755, true);
    $run_dir = adaptive_run_dir($target_dir);
    @mkdir($run_dir, 0755, true);

    $cmd = [
        escapeshellarg($python),
        '-m', 'pershing_adapter',
        $subcommand,
        '--url', escapeshellarg($url),
        '--slug', escapeshellarg($slug),
        '--out', escapeshellarg($target_dir),
        '--capture-endpoint', escapeshellarg($capture_endpoint),
    ];
    if ($title !== null && $title !== '') {
        $cmd[] = '--title';
        $cmd[] = escapeshellarg($title);
    }
    foreach ($extra_hosts as $h) {
        if (!is_string($h) || $h === '') continue;
        $cmd[] = '--allow-host';
        $cmd[] = escapeshellarg($h);
    }
    $stdout_log = $run_dir . '/stdout.log';
    $stderr_log = $run_dir . '/stderr.log';
    $pid_file   = $run_dir . '/pid';
    $exit_file  = $run_dir . '/exit_code';
    $finish_f   = $run_dir . '/finished_at';
    $started_f  = $run_dir . '/started_at';

    adaptive_write_state($run_dir, 'pending');
    @file_put_contents($started_f, (string) time());

    // Detach: run inside the adapter directory so Python finds the package;
    // redirect streams; write our own state transitions via a shell wrapper
    // that captures the exit code and marks done/failed.
    $joined = implode(' ', $cmd);
    $wrapper = sprintf(
        'cd %s && (echo running > %s && %s > %s 2> %s; code=$?; echo $code > %s; date +%%s > %s; [ $code -eq 0 ] && echo done > %s || echo failed > %s) &',
        escapeshellarg(adaptive_adapter_root()),
        escapeshellarg($run_dir . '/state.txt'),
        $joined,
        escapeshellarg($stdout_log),
        escapeshellarg($stderr_log),
        escapeshellarg($exit_file),
        escapeshellarg($finish_f),
        escapeshellarg($run_dir . '/state.txt'),
        escapeshellarg($run_dir . '/state.txt'),
    );

    // `/bin/sh -c '... &'` detaches the inner command from this request.
    $descriptor = [
        0 => ['pipe', 'r'],
        1 => ['pipe', 'w'],
        2 => ['pipe', 'w'],
    ];
    $proc = proc_open(['/bin/sh', '-c', $wrapper], $descriptor, $pipes);
    if (!is_resource($proc)) {
        adaptive_write_state($run_dir, 'failed');
        @file_put_contents($stderr_log, 'proc_open failed');
        return ['ok' => false, 'error' => 'Failed to spawn adapter subprocess.'];
    }
    foreach ($pipes as $p) { @fclose($p); }
    // The shell returns immediately after backgrounding; we grab its own pid
    // but the actual adapter pid is captured by the wrapper writing $! —
    // we store the shell pid as best-effort.
    $status = proc_get_status($proc);
    @file_put_contents($pid_file, (string) ($status['pid'] ?? ''));
    proc_close($proc);

    return ['ok' => true, 'pid' => (int) ($status['pid'] ?? 0), 'run_dir' => $run_dir];
}

/* ------------------------------------------------------------------ *
 *  Status
 * ------------------------------------------------------------------ */

/**
 * @return array{
 *   state: string, started_at?: int, finished_at?: int, exit_code?: int,
 *   stdout_tail?: string, stderr_tail?: string, result?: array, meta_exists: bool
 * }
 */
function adaptive_status(string $target_dir, int $tail_bytes = 4096): array {
    $run_dir = adaptive_run_dir($target_dir);
    $out = [
        'state'       => adaptive_read_state($run_dir),
        'meta_exists' => is_file($target_dir . '/meta.json'),
    ];
    foreach (['started_at' => 'started_at', 'finished_at' => 'finished_at', 'exit_code' => 'exit_code'] as $k => $f) {
        $p = $run_dir . '/' . $f;
        if (is_file($p)) $out[$k] = (int) trim((string) @file_get_contents($p));
    }
    foreach (['stdout_tail' => 'stdout.log', 'stderr_tail' => 'stderr.log'] as $k => $f) {
        $p = $run_dir . '/' . $f;
        if (!is_file($p)) continue;
        $size = (int) filesize($p);
        $fh   = @fopen($p, 'rb');
        if ($fh === false) continue;
        $start = max(0, $size - $tail_bytes);
        fseek($fh, $start);
        $out[$k] = (string) fread($fh, $tail_bytes);
        fclose($fh);
    }
    // On success, parse the adapter's stdout JSON into result[].
    if (($out['state'] ?? '') === 'done' && isset($out['stdout_tail'])) {
        $decoded = json_decode(trim($out['stdout_tail']), true);
        if (is_array($decoded)) $out['result'] = $decoded;
    }
    return $out;
}

/* ------------------------------------------------------------------ *
 *  Cancel
 * ------------------------------------------------------------------ */

function adaptive_cancel(string $target_dir): bool {
    $run_dir  = adaptive_run_dir($target_dir);
    $pid_file = $run_dir . '/pid';
    if (!is_file($pid_file)) return false;
    $pid = (int) trim((string) @file_get_contents($pid_file));
    if ($pid <= 0) return false;
    // Terminate the shell wrapper's process group so children die too.
    @posix_kill(-$pid, SIGTERM);
    @posix_kill($pid, SIGTERM);
    adaptive_write_state($run_dir, 'cancelled');
    return true;
}
