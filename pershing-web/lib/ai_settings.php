<?php
/**
 * lib/ai_settings.php — encrypted store + probe for the AI provider config.
 *
 * Settings live in `data/ai-settings.json` with the API key encrypted with
 * libsodium (`crypto_secretbox`). The 32-byte master key is read from the
 * ENV var `PERSHING_AI_MASTER_KEY` (base64 or raw); if absent, a fresh one is
 * generated on first save and written to `data/.ai-master-key` (chmod 0600).
 *
 * The settings are consumed by:
 *   - the classifier (Phase 2) that decides between Agentic sub-modes
 *   - any future Pershing surface that needs an LLM call
 *
 * Only ONE provider at a time — operators who want a second use OpenRouter.
 *
 * Nothing in this file talks to the provider; see ai_settings_test() for the
 * probe (one short /chat/completions POST). The operator's key never leaves
 * this host except as a provider API call initiated by them.
 */

const AI_SETTINGS_PATH = __DIR__ . '/../data/ai-settings.json';
const AI_MASTER_KEY_PATH = __DIR__ . '/../data/.ai-master-key';
const AI_MASTER_KEY_ENV  = 'PERSHING_AI_MASTER_KEY';

const AI_PROVIDERS = [
    'openrouter' => [
        'label'         => 'OpenRouter',
        'base_url'      => 'https://openrouter.ai/api/v1',
        'default_model' => 'moonshotai/kimi-k3.1-pro',
        'suggested'     => [
            'moonshotai/kimi-k3.1-pro',
            'openai/gpt-4o-mini',
            'anthropic/claude-haiku-5-5',
            'deepseek/deepseek-chat',
        ],
    ],
    'openai' => [
        'label'         => 'OpenAI (or OpenAI-compatible)',
        'base_url'      => 'https://api.openai.com/v1',
        'default_model' => 'gpt-4o-mini',
        'suggested'     => ['gpt-4o-mini', 'gpt-4o', 'gpt-4.1-mini'],
    ],
    'custom' => [
        'label'         => 'Custom OpenAI-compatible',
        'base_url'      => '',
        'default_model' => '',
        'suggested'     => [],
    ],
];

/* ------------------------------------------------------------------ *
 *  Master key
 * ------------------------------------------------------------------ */

/** Return 32-byte raw master key, generating + persisting one on first use. */
function ai_settings_master_key(): string {
    if (!function_exists('sodium_crypto_secretbox')) {
        throw new RuntimeException('libsodium (ext-sodium) is required for AI settings encryption.');
    }
    $env = getenv(AI_MASTER_KEY_ENV);
    if (is_string($env) && $env !== '') {
        $raw = base64_decode($env, true);
        if ($raw !== false && strlen($raw) === SODIUM_CRYPTO_SECRETBOX_KEYBYTES) return $raw;
        if (strlen($env) === SODIUM_CRYPTO_SECRETBOX_KEYBYTES) return $env;
    }
    if (is_file(AI_MASTER_KEY_PATH)) {
        $raw = base64_decode((string) file_get_contents(AI_MASTER_KEY_PATH), true);
        if ($raw !== false && strlen($raw) === SODIUM_CRYPTO_SECRETBOX_KEYBYTES) return $raw;
    }
    $raw = random_bytes(SODIUM_CRYPTO_SECRETBOX_KEYBYTES);
    @file_put_contents(AI_MASTER_KEY_PATH, base64_encode($raw), LOCK_EX);
    @chmod(AI_MASTER_KEY_PATH, 0600);
    return $raw;
}

/* ------------------------------------------------------------------ *
 *  Load / save
 * ------------------------------------------------------------------ */

function ai_settings_load(): array {
    $default = [
        'configured'      => false,
        'provider'        => '',
        'base_url'        => '',
        'model'           => '',
        'key_masked'      => '',
        'last_tested_at'  => 0,
        'last_test_ok'    => null,
        'last_error'      => '',
        'updated_at'      => 0,
    ];
    if (!is_file(AI_SETTINGS_PATH)) return $default;
    $raw = @file_get_contents(AI_SETTINGS_PATH);
    $data = json_decode($raw ?: '', true);
    if (!is_array($data)) return $default;
    return [
        'configured'      => !empty($data['key_enc']),
        'provider'        => (string) ($data['provider'] ?? ''),
        'base_url'        => (string) ($data['base_url'] ?? ''),
        'model'           => (string) ($data['model'] ?? ''),
        'key_masked'      => (string) ($data['key_masked'] ?? ''),
        'last_tested_at'  => (int)    ($data['last_tested_at'] ?? 0),
        'last_test_ok'    => $data['last_test_ok'] ?? null,
        'last_error'      => (string) ($data['last_error'] ?? ''),
        'updated_at'      => (int)    ($data['updated_at'] ?? 0),
    ];
}

/**
 * Merge $patch into stored settings. Only `key` (plaintext) is special-cased:
 * it's encrypted on the way in and never written in clear. An empty `key` on
 * save leaves the existing encrypted key in place.
 *
 * @throws RuntimeException on validation or crypto errors.
 */
function ai_settings_save(array $patch): array {
    $existing_raw = is_file(AI_SETTINGS_PATH)
        ? json_decode((string) @file_get_contents(AI_SETTINGS_PATH), true) : null;
    if (!is_array($existing_raw)) $existing_raw = [];

    $provider = isset($patch['provider']) ? strtolower(trim((string) $patch['provider'])) : ($existing_raw['provider'] ?? '');
    if (!isset(AI_PROVIDERS[$provider])) {
        throw new RuntimeException('Unknown provider: ' . $provider);
    }
    $preset = AI_PROVIDERS[$provider];
    $base_url = trim((string) ($patch['base_url'] ?? $existing_raw['base_url'] ?? $preset['base_url']));
    if ($base_url === '') $base_url = $preset['base_url'];
    if (!filter_var($base_url, FILTER_VALIDATE_URL)) {
        throw new RuntimeException('Base URL is not a valid URL.');
    }
    $model = trim((string) ($patch['model'] ?? $existing_raw['model'] ?? $preset['default_model']));
    if ($model === '') $model = $preset['default_model'];
    if ($model === '') {
        throw new RuntimeException('Model is required.');
    }

    $key_enc   = $existing_raw['key_enc']   ?? '';
    $key_nonce = $existing_raw['key_nonce'] ?? '';
    $key_masked = (string) ($existing_raw['key_masked'] ?? '');

    $key_plain = isset($patch['key']) ? (string) $patch['key'] : '';
    if ($key_plain !== '') {
        if (strlen($key_plain) < 8) throw new RuntimeException('API key looks too short.');
        $mk = ai_settings_master_key();
        $nonce = random_bytes(SODIUM_CRYPTO_SECRETBOX_NONCEBYTES);
        $cipher = sodium_crypto_secretbox($key_plain, $nonce, $mk);
        $key_enc   = base64_encode($cipher);
        $key_nonce = base64_encode($nonce);
        $key_masked = ai_settings_mask_key($key_plain);
    } elseif ($key_enc === '') {
        throw new RuntimeException('API key is required on first save.');
    }

    $data = [
        'provider'       => $provider,
        'base_url'       => $base_url,
        'model'          => $model,
        'key_enc'        => $key_enc,
        'key_nonce'      => $key_nonce,
        'key_masked'     => $key_masked,
        'last_tested_at' => (int) ($existing_raw['last_tested_at'] ?? 0),
        'last_test_ok'   => $existing_raw['last_test_ok'] ?? null,
        'last_error'     => (string) ($existing_raw['last_error'] ?? ''),
        'updated_at'     => time(),
    ];
    _ai_settings_atomic_write($data);

    return ai_settings_load();
}

function ai_settings_get_key(): ?string {
    if (!is_file(AI_SETTINGS_PATH)) return null;
    $raw = json_decode((string) @file_get_contents(AI_SETTINGS_PATH), true);
    if (!is_array($raw) || empty($raw['key_enc']) || empty($raw['key_nonce'])) return null;
    $cipher = base64_decode((string) $raw['key_enc'], true);
    $nonce  = base64_decode((string) $raw['key_nonce'], true);
    if ($cipher === false || $nonce === false) return null;
    $mk = ai_settings_master_key();
    $plain = @sodium_crypto_secretbox_open($cipher, $nonce, $mk);
    return is_string($plain) ? $plain : null;
}

function ai_settings_mask_key(string $key): string {
    $n = strlen($key);
    if ($n <= 8) return str_repeat('•', $n);
    return substr($key, 0, 3) . str_repeat('•', max(4, $n - 7)) . substr($key, -4);
}

function _ai_settings_atomic_write(array $data): void {
    @mkdir(dirname(AI_SETTINGS_PATH), 0755, true);
    $tmp = AI_SETTINGS_PATH . '.tmp';
    @file_put_contents($tmp, json_encode($data, JSON_PRETTY_PRINT));
    @chmod($tmp, 0600);
    @rename($tmp, AI_SETTINGS_PATH);
}

/* ------------------------------------------------------------------ *
 *  Test connection
 * ------------------------------------------------------------------ */

/**
 * Hit the provider's /chat/completions with a 3-token probe. Returns
 * ['ok'=>bool, 'latency_ms'=>int, 'error'=>string].
 */
function ai_settings_test(): array {
    $cfg = ai_settings_load();
    if (!$cfg['configured']) {
        return _ai_test_record(['ok' => false, 'latency_ms' => 0, 'error' => 'Not configured.']);
    }
    $key = ai_settings_get_key();
    if ($key === null) {
        return _ai_test_record(['ok' => false, 'latency_ms' => 0, 'error' => 'Could not decrypt API key.']);
    }
    $url  = rtrim($cfg['base_url'], '/') . '/chat/completions';
    $body = json_encode([
        'model'    => $cfg['model'],
        'messages' => [['role' => 'user', 'content' => 'ping']],
        'max_tokens' => 3,
    ]);
    $ch = curl_init($url);
    curl_setopt_array($ch, [
        CURLOPT_POST           => true,
        CURLOPT_POSTFIELDS     => $body,
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_TIMEOUT        => 15,
        CURLOPT_CONNECTTIMEOUT => 5,
        CURLOPT_HTTPHEADER     => [
            'Authorization: Bearer ' . $key,
            'Content-Type: application/json',
            'HTTP-Referer: pershing-adapter',
            'X-Title: Pershing',
        ],
    ]);
    $t0 = microtime(true);
    $resp = curl_exec($ch);
    $dt  = (int) round((microtime(true) - $t0) * 1000);
    $status = (int) curl_getinfo($ch, CURLINFO_HTTP_CODE);
    $cerr   = curl_error($ch);
    curl_close($ch);

    if ($resp === false) {
        return _ai_test_record(['ok' => false, 'latency_ms' => $dt, 'error' => 'network: ' . $cerr]);
    }
    if ($status < 200 || $status >= 300) {
        $short = substr((string) $resp, 0, 300);
        return _ai_test_record(['ok' => false, 'latency_ms' => $dt, 'error' => "http {$status}: {$short}"]);
    }
    $j = json_decode((string) $resp, true);
    if (!is_array($j) || empty($j['choices'])) {
        return _ai_test_record(['ok' => false, 'latency_ms' => $dt, 'error' => 'response missing choices']);
    }
    return _ai_test_record(['ok' => true, 'latency_ms' => $dt, 'error' => '']);
}

function _ai_test_record(array $result): array {
    $raw = is_file(AI_SETTINGS_PATH) ? json_decode((string) @file_get_contents(AI_SETTINGS_PATH), true) : null;
    if (is_array($raw)) {
        $raw['last_tested_at'] = time();
        $raw['last_test_ok']   = (bool) $result['ok'];
        $raw['last_error']     = (string) $result['error'];
        _ai_settings_atomic_write($raw);
    }
    return $result;
}
