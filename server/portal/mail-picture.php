<?php
/* The picture of one of the signed-in player's mails (?id=N&v=<its digest>), as the mailbox shows it: their own alone, as the mail itself. */
require __DIR__ . '/lib.php';
require __DIR__ . '/goals_lib.php';
require_sign_in(true);

$id = is_string($_GET['id'] ?? null) && ctype_digit($_GET['id']) && strlen($_GET['id']) < 19 ? (int)$_GET['id'] : 0;
$guid = site_me();
$db = db();
// Another's mail, one taken back before it was opened and one without a picture are all the same to whoever asks: not there.
$row = $db !== null && $guid !== null && mail_one($db, $guid, $id) !== null ? rows($db, 'SELECT type, digest, data FROM MailPicture WHERE mail_id = :m', [':m' => $id])[0] ?? null : null;
if ($row === null) {
    http_response_code($db === null ? 503 : 404);
    exit;
}
$picture = base64_decode((string)$row['data']);
header('Content-Type: ' . $row['type']);
header('Content-Length: ' . strlen($picture));
// At the address with its own digest it is always this one, so the browser keeps it as long as it likes, for this player alone. At any other
// it is not kept: the number can be another mail's once a backup was restored.
header('Cache-Control: private, ' . (($_GET['v'] ?? null) === $row['digest'] ? 'max-age=31536000, immutable' : 'no-store'));
echo $picture;
