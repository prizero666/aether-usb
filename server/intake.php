<?php
/**
 * PRIZERO / Aether intake endpoint.
 *
 * Upload this file to your store, for example:
 *   https://prizero.net/aether/intake.php
 *
 * 1. Create the table with schema.sql.
 * 2. Edit the constants below (DB + TOKEN + BASE_URL).
 * 3. In aether_config.json on the USB set:
 *      "api_url": "https://prizero.net/aether/intake.php",
 *      "api_token": "the-same-long-random-token",
 *      "upload_enabled": true,
 *      "qr_base_url": "https://prizero.net/aether/intake.php"
 *
 * The endpoint accepts:
 *   POST JSON body (the Aether report)  -> stores it, returns {ok,id,url}
 *   GET  ?d=<base64url zlib payload>    -> decodes the QR payload
 *   GET  ?id=<report id>                -> returns the stored report
 *
 * It is intentionally small and framework-free.  Keep the token secret.
 */

declare(strict_types=1);
header('Content-Type: application/json; charset=utf-8');
header('X-Content-Type-Options: nosniff');

// ------------------------------------------------------------------ settings
const DB_HOST = 'localhost';
const DB_NAME = 'u271342724_store';       // <-- your database name
const DB_USER = 'CHANGE_ME';               // <-- your database user
const DB_PASS = 'CHANGE_ME';               // <-- your database password
const TOKEN   = 'CHANGE_ME_TO_A_LONG_RANDOM_TOKEN';
const BASE_URL = 'https://prizero.net/aether/intake.php';
const TABLE   = 'aether_intakes';

function out(int $code, array $data): void {
    http_response_code($code);
    echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

function b64url_decode(string $s): string {
    $s = strtr($s, '-_', '+/');
    $pad = strlen($s) % 4;
    if ($pad) $s .= str_repeat('=', 4 - $pad);
    $raw = base64_decode($s, true);
    return $raw === false ? '' : $raw;
}

function db(): PDO {
    $dsn = 'mysql:host=' . DB_HOST . ';dbname=' . DB_NAME . ';charset=utf8mb4';
    return new PDO($dsn, DB_USER, DB_PASS, [
        PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
        PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
    ]);
}

// ------------------------------------------------------------------ GET: QR / report
if ($_SERVER['REQUEST_METHOD'] === 'GET') {
    if (!empty($_GET['d'])) {
        $raw = b64url_decode((string)$_GET['d']);
        $json = $raw ? @gzuncompress($raw) : false;
        if ($json === false) out(400, ['ok' => false, 'error' => 'bad compressed payload']);
        $data = json_decode($json, true);
        if (!is_array($data)) out(400, ['ok' => false, 'error' => 'bad JSON']);
        out(200, ['ok' => true, 'payload' => $data]);
    }
    if (!empty($_GET['id'])) {
        try {
            $stmt = db()->prepare('SELECT report_id, serial, brand, model, grade, score, verdict, payload, created_at FROM ' . TABLE . ' WHERE report_id = ? LIMIT 1');
            $stmt->execute([(string)$_GET['id']]);
            $row = $stmt->fetch();
            if (!$row) out(404, ['ok' => false, 'error' => 'not found']);
            $row['payload'] = json_decode($row['payload'], true);
            out(200, ['ok' => true, 'report' => $row]);
        } catch (Throwable $e) {
            out(500, ['ok' => false, 'error' => 'database error']);
        }
    }
    out(400, ['ok' => false, 'error' => 'missing id or d']);
}

// ------------------------------------------------------------------ POST: intake
if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    out(405, ['ok' => false, 'error' => 'method not allowed']);
}

$token = $_SERVER['HTTP_X_AETHER_TOKEN'] ?? '';
if (!hash_equals(TOKEN, (string)$token)) {
    out(401, ['ok' => false, 'error' => 'bad token']);
}

$body = file_get_contents('php://input');
if ($body === false || strlen($body) > 2_000_000) {
    out(413, ['ok' => false, 'error' => 'body too large']);
}
$data = json_decode($body, true);
if (!is_array($data) || ($data['schema'] ?? '') !== 'aether.intake.v1') {
    out(422, ['ok' => false, 'error' => 'expected aether.intake.v1 JSON']);
}

$id = (string)($data['id'] ?? '');
if ($id === '' || strlen($id) > 80) out(422, ['ok' => false, 'error' => 'missing report id']);

$device = is_array($data['device'] ?? null) ? $data['device'] : [];
$serial = (string)($device['serial'] ?? '');
$brand  = (string)($device['brand'] ?? '');
$model  = (string)($device['model'] ?? '');
$grade  = (string)($data['grade'] ?? '');
$score  = (int)($data['score'] ?? 0);
$verdict = (string)($data['verdict'] ?? '');
$tech   = (string)($data['technician'] ?? '');
$created = (string)($data['created_at'] ?? date('Y-m-d H:i:s'));
$created = str_replace('T', ' ', $created);

try {
    $pdo = db();
    $stmt = $pdo->prepare(
        'INSERT INTO ' . TABLE . ' (report_id, serial, brand, model, grade, score, verdict, technician, payload, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
         ON DUPLICATE KEY UPDATE
           serial = VALUES(serial), brand = VALUES(brand), model = VALUES(model),
           grade = VALUES(grade), score = VALUES(score), verdict = VALUES(verdict),
           technician = VALUES(technician), payload = VALUES(payload)'
    );
    $stmt->execute([
        $id, $serial, $brand, $model, $grade, $score, $verdict, $tech,
        json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES), $created,
    ]);
    out(200, [
        'ok' => true,
        'id' => $id,
        'url' => BASE_URL . '?id=' . rawurlencode($id),
    ]);
} catch (Throwable $e) {
    // Do not leak DB details to the laptop.
    out(500, ['ok' => false, 'error' => 'database error']);
}
