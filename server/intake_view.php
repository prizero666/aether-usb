<?php
/**
 * Minimal read-only viewer for aether_intakes.
 *
 * Upload next to intake.php and open:
 *   https://prizero.net/aether/intake_view.php?token=YOUR_TOKEN
 *
 * Change TOKEN and the DB constants below to match intake.php.
 * This page is intentionally simple; the JSON API is the integration point.
 */
declare(strict_types=1);
const DB_HOST = 'localhost';
const DB_NAME = 'u271342724_store';
const DB_USER = 'CHANGE_ME';
const DB_PASS = 'CHANGE_ME';
const TOKEN   = 'CHANGE_ME_TO_A_LONG_RANDOM_TOKEN';
const TABLE   = 'aether_intakes';

if (($_GET['token'] ?? '') !== TOKEN) {
    http_response_code(403);
    echo 'Forbidden';
    exit;
}

try {
    $pdo = new PDO('mysql:host=' . DB_HOST . ';dbname=' . DB_NAME . ';charset=utf8mb4',
        DB_USER, DB_PASS, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
                           PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC]);
    $rows = $pdo->query('SELECT report_id,serial,brand,model,grade,score,verdict,created_at
                         FROM ' . TABLE . ' ORDER BY id DESC LIMIT 100')->fetchAll();
} catch (Throwable $e) {
    http_response_code(500);
    echo 'Database error';
    exit;
}
?><!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Aether intakes</title>
<style>
body{font-family:Tahoma,Arial,sans-serif;background:#0B1220;color:#E5E7EB;padding:24px}
h1{color:#F97316}
table{width:100%;border-collapse:collapse;background:#111C2E}
th,td{padding:9px;border-bottom:1px solid #1B2A44;text-align:right}
th{color:#94A3B8;font-size:12px}
tr:hover{background:#1B2A44}
a{color:#38BDF8}
.badge{padding:2px 8px;border-radius:6px;background:#22C55E;color:#08111f;font-weight:bold}
</style></head><body>
<h1>AETHER · PRIZERO intakes</h1>
<p>Latest 100 reports. <a href="intake.php?token=<?= htmlspecialchars(TOKEN) ?>">API</a></p>
<table>
<tr><th>Report</th><th>Serial</th><th>Device</th><th>Grade</th><th>Score</th><th>Verdict</th><th>Date</th></tr>
<?php foreach ($rows as $r): ?>
<tr>
  <td><?= htmlspecialchars($r['report_id']) ?></td>
  <td><?= htmlspecialchars((string)$r['serial']) ?></td>
  <td><?= htmlspecialchars(trim(($r['brand'] ?? '') . ' ' . ($r['model'] ?? ''))) ?></td>
  <td><span class="badge"><?= htmlspecialchars((string)$r['grade']) ?></span></td>
  <td><?= (int)$r['score'] ?></td>
  <td><?= htmlspecialchars((string)$r['verdict']) ?></td>
  <td><?= htmlspecialchars((string)$r['created_at']) ?></td>
</tr>
<?php endforeach; ?>
</table>
</body></html>
