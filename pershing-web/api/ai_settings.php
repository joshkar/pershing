<?php
/**
 * api/ai_settings.php — CRUD + test probe for the AI provider config.
 *
 *   GET                                → current config (key_masked only)
 *   POST  action=save                  → persist provider/baseURL/model/key
 *   POST  action=test                  → probe /chat/completions (3 tokens)
 *   POST  action=presets               → list providers + defaults
 *
 * Auth-gated like the rest of the panel endpoints. The API key never leaves
 * this host except as the operator's own test call to the provider.
 */

ob_start();

require_once __DIR__ . '/../auth.php';
require_once __DIR__ . '/../lib/ai_settings.php';

auth_boot();
header('Content-Type: application/json');

if (auth_user() === null) {
    http_response_code(401);
    echo json_encode(['ok' => false, 'error' => 'Not authenticated.']);
    exit;
}

function reply(int $code, array $payload): void {
    while (ob_get_level()) ob_end_clean();
    http_response_code($code);
    echo json_encode($payload);
    exit;
}

$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
$action = $_REQUEST['action'] ?? '';

if ($method === 'GET' && $action === '') {
    reply(200, ['ok' => true, 'config' => ai_settings_load(), 'presets' => AI_PROVIDERS]);
}

if ($method === 'GET' && $action === 'presets') {
    reply(200, ['ok' => true, 'presets' => AI_PROVIDERS]);
}

if ($method === 'POST' && $action === 'save') {
    $patch = [
        'provider' => (string) ($_POST['provider'] ?? ''),
        'base_url' => (string) ($_POST['base_url'] ?? ''),
        'model'    => (string) ($_POST['model'] ?? ''),
        'key'      => (string) ($_POST['key'] ?? ''),
    ];
    try {
        $saved = ai_settings_save($patch);
    } catch (Throwable $e) {
        reply(400, ['ok' => false, 'error' => $e->getMessage()]);
    }
    reply(200, ['ok' => true, 'config' => $saved]);
}

if ($method === 'POST' && $action === 'test') {
    $result = ai_settings_test();
    reply(200, [
        'ok'         => (bool) $result['ok'],
        'latency_ms' => (int) ($result['latency_ms'] ?? 0),
        'error'      => (string) ($result['error'] ?? ''),
        'config'     => ai_settings_load(),
    ]);
}

reply(400, ['ok' => false, 'error' => 'Unknown action.']);
