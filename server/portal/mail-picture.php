<?php
/* The picture of one of the signed-in player's mails (?id=N), as the mailbox shows it: their own alone, as the mail itself. */
require __DIR__ . '/lib.php';
require __DIR__ . '/goals_lib.php';
require_sign_in(true);

$id = is_string($_GET['id'] ?? null) && ctype_digit($_GET['id']) && strlen($_GET['id']) < 19 ? (int)$_GET['id'] : 0;
$guid = site_me();
$db = db();
// Another's mail, one taken back before it was opened and one without a picture are all the same to whoever asks: not there.
$row = $db !== null && $guid !== null && mail_one($db, $guid, $id) !== null ? rows($db, 'SELECT type, data FROM MailPicture WHERE mail_id = :m', [':m' => $id])[0] ?? null : null;
if ($row === null) {
    http_response_code($db === null ? 503 : 404);
    exit;
}
$picture = base64_decode((string)$row['data']);
header('Content-Type: ' . $row['type']);
header('Content-Length: ' . strlen($picture));
// A mail is never changed, so its picture is kept as long as the browser likes, for this player alone.
header('Cache-Control: private, max-age=31536000, immutable');
echo $picture;
