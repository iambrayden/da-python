<?php

declare(strict_types=1);

namespace PyApps;

const SPOOL_DIR = '/usr/local/directadmin/plugins/pyapps/spool';
const STATE_DIR = '/var/lib/pyapps/state';
const HEARTBEAT_FILE = '/var/lib/pyapps/heartbeat.json';
const MAX_PENDING = 20;
const DEFAULT_RATE_LIMIT = 20;

const RE_APP = '/^[a-z][a-z0-9-]{1,30}$/';
const RE_ENTRYPOINT = '/^[A-Za-z_][A-Za-z0-9_.]*:[A-Za-z_][A-Za-z0-9_]*$/';
const RE_USER = '/^[a-z][a-z0-9]{0,30}$/';
const RE_DOMAIN = '/^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$/';
const RE_SUBPATH = '/^(?:\/[A-Za-z0-9][A-Za-z0-9_-]{0,62}){1,4}$/';
const RE_PYTHON = '/^3\.(?:9|1[0-9])$/';
const RE_ENV_KEY = '/^[A-Za-z_][A-Za-z0-9_]{0,63}$/';
const RE_MEMORY = '/^(?:[1-9][0-9]{0,6}[KMG]|infinity)$/';
const RE_CPU = '/^[1-9][0-9]{0,4}%$/';

final class Request
{
    public string $user;
    public array $get;
    public array $post;
    public bool $isPost;

    public function __construct()
    {
        $user = (string) getenv('USERNAME');
        if (!preg_match(RE_USER, $user)) {
            throw new \RuntimeException('Unknown DirectAdmin account');
        }
        $this->user = $user;
        $this->get = self::decode((string) getenv('QUERY_STRING'));
        $this->post = self::decode((string) getenv('POST'));
        $this->isPost = strtoupper((string) getenv('REQUEST_METHOD')) === 'POST';
    }

    private static function decode(string $raw): array
    {
        if ($raw === '') {
            return [];
        }
        $out = [];
        parse_str(html_entity_decode($raw, ENT_QUOTES | ENT_HTML5, 'UTF-8'), $out);
        return $out;
    }

    public function str(array $source, string $key, int $max = 256): string
    {
        $value = $source[$key] ?? '';
        if (!is_string($value)) {
            return '';
        }
        return substr(trim($value), 0, $max);
    }
}

final class Csrf
{
    public static function token(string $user): string
    {
        return hash_hmac('sha256', 'pyapps|' . (string) getenv('SESSION_ID'), self::secret($user));
    }

    public static function valid(string $user, array $post): bool
    {
        $given = $post['csrf'] ?? '';
        return is_string($given) && $given !== '' && hash_equals(self::token($user), $given);
    }

    private static function secret(string $user): string
    {
        $dir = Spool::dir($user);
        $file = $dir . '/.csrf';
        if (is_file($file) && !is_link($file)) {
            $secret = (string) file_get_contents($file);
            if (strlen($secret) === 64) {
                return $secret;
            }
        }
        $secret = bin2hex(random_bytes(32));
        $tmp = $dir . '/.csrf.' . bin2hex(random_bytes(6)) . '.tmp';
        $old = umask(0077);
        try {
            if (file_put_contents($tmp, $secret, LOCK_EX) !== 64 || !rename($tmp, $file)) {
                @unlink($tmp);
                throw new \RuntimeException('Could not initialise form protection');
            }
        } finally {
            umask($old);
        }
        return $secret;
    }
}

final class Spool
{
    public static function dir(string $user): string
    {
        $dir = SPOOL_DIR . '/' . $user;
        if (!is_dir($dir) || is_link($dir) || (function_exists('posix_geteuid') && fileowner($dir) !== posix_geteuid())) {
            throw new \RuntimeException('The pyapps service has not prepared this account yet. Try again in a minute.');
        }
        return $dir;
    }

    public static function submit(string $user, string $action, array $params, int $rateLimit): string
    {
        $dir = self::dir($user);
        $pending = glob($dir . '/*.job') ?: [];
        if (count($pending) >= MAX_PENDING) {
            throw new \RuntimeException('Too many pending requests. Wait for them to finish.');
        }
        self::throttle($dir, $rateLimit);
        $id = bin2hex(random_bytes(12));
        $payload = json_encode(['id' => $id, 'action' => $action, 'params' => $params, 'created' => time()], JSON_UNESCAPED_SLASHES);
        if ($payload === false || strlen($payload) > 60000) {
            throw new \RuntimeException('Request is too large');
        }
        $tmp = $dir . '/.' . $id . '.tmp';
        $old = umask(0077);
        try {
            if (file_put_contents($tmp, $payload, LOCK_EX) !== strlen($payload) || !rename($tmp, $dir . '/' . $id . '.job')) {
                @unlink($tmp);
                throw new \RuntimeException('Could not queue the request');
            }
        } finally {
            umask($old);
        }
        return $id;
    }

    private static function throttle(string $dir, int $limit): void
    {
        $file = $dir . '/.rate';
        $old = umask(0077);
        $handle = fopen($file, 'c+');
        umask($old);
        if ($handle === false) {
            return;
        }
        try {
            flock($handle, LOCK_EX);
            $raw = stream_get_contents($handle);
            $now = time();
            $hits = array_values(array_filter(
                array_map('intval', $raw ? explode(',', $raw) : []),
                static fn (int $t): bool => $now - $t < 60
            ));
            if (count($hits) >= max(1, $limit)) {
                throw new \RuntimeException('Too many requests. Wait a minute and try again.');
            }
            $hits[] = $now;
            ftruncate($handle, 0);
            rewind($handle);
            fwrite($handle, implode(',', $hits));
        } finally {
            flock($handle, LOCK_UN);
            fclose($handle);
        }
    }
}

final class State
{
    public static function read(string $user, string $name): ?array
    {
        if (!preg_match('/^[a-z0-9_.-]+$/', $name) || strpos($name, '..') !== false) {
            return null;
        }
        $file = STATE_DIR . '/' . $user . '/' . $name;
        if (!is_file($file)) {
            return null;
        }
        $data = json_decode((string) file_get_contents($file), true);
        return is_array($data) ? $data : null;
    }

    public static function logPath(string $user, string $app, string $kind): ?string
    {
        if (!preg_match('/^[a-z0-9.-]{2,40}$/', $app) || !in_array($kind, ['install', 'journal'], true)) {
            return null;
        }
        return STATE_DIR . '/' . $user . '/logs/' . $app . '.' . $kind . '.log';
    }

    public static function readLog(string $user, string $app, string $kind, int $offset = -1, int $max = 262144): array
    {
        $path = self::logPath($user, $app, $kind);
        if ($path === null || !is_file($path)) {
            return ['offset' => 0, 'size' => 0, 'data' => '', 'reset' => false];
        }
        clearstatcache(true, $path);
        $size = (int) filesize($path);
        $reset = $offset > $size;
        if ($offset < 0 || $reset) {
            $offset = $reset ? 0 : max(0, $size - $max);
        }
        $length = min($max, $size - $offset);
        $data = $length > 0 ? (string) file_get_contents($path, false, null, $offset, $length) : '';
        return ['offset' => $offset + strlen($data), 'size' => $size, 'data' => $data, 'reset' => $reset];
    }

    public static function heartbeatAge(): ?int
    {
        $data = is_file(HEARTBEAT_FILE) ? json_decode((string) file_get_contents(HEARTBEAT_FILE), true) : null;
        if (!is_array($data) || !isset($data['time'])) {
            return null;
        }
        return max(0, time() - (int) $data['time']);
    }
}

function h($value): string
{
    return htmlspecialchars((string) $value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function uptime(?int $seconds): string
{
    if ($seconds === null) {
        return '-';
    }
    $days = intdiv($seconds, 86400);
    $hours = intdiv($seconds % 86400, 3600);
    $minutes = intdiv($seconds % 3600, 60);
    if ($days > 0) {
        return sprintf('%dd %dh', $days, $hours);
    }
    if ($hours > 0) {
        return sprintf('%dh %dm', $hours, $minutes);
    }
    return sprintf('%dm %ds', $minutes, $seconds % 60);
}

function ago(int $time): string
{
    $delta = max(0, time() - $time);
    if ($delta < 60) {
        return $delta . 's ago';
    }
    if ($delta < 3600) {
        return intdiv($delta, 60) . 'm ago';
    }
    if ($delta < 86400) {
        return intdiv($delta, 3600) . 'h ago';
    }
    return date('Y-m-d H:i', $time);
}

function badge(string $status, string $kind = 'app'): string
{
    $maps = [
        'app' => [
            'running' => 'ok', 'starting' => 'busy', 'stopping' => 'busy', 'creating' => 'busy',
            'failed' => 'bad', 'error' => 'bad', 'missing' => 'bad',
        ],
        'job' => ['queued' => 'busy', 'running' => 'busy', 'done' => 'ok', 'failed' => 'bad'],
    ];
    $class = $maps[$kind][$status] ?? 'idle';
    return '<span class="pa-badge pa-' . $class . '" data-status="' . h($status) . '">' . h($status) . '</span>';
}

function parse_env_text(string $text): array
{
    $vars = [];
    $seen = [];
    foreach (preg_split('/\r\n|\n|\r/', $text) as $number => $line) {
        if (trim($line) === '') {
            continue;
        }
        $pos = strpos($line, '=');
        if ($pos === false) {
            throw new \InvalidArgumentException(sprintf('Line %d must look like NAME=value', $number + 1));
        }
        $key = trim(substr($line, 0, $pos));
        $value = substr($line, $pos + 1);
        if (!preg_match(RE_ENV_KEY, $key) || strpos($key, 'PYAPPS_') === 0 || in_array($key, ['SCRIPT_NAME', 'HOME', 'PYTHONUNBUFFERED'], true)) {
            throw new \InvalidArgumentException(sprintf('Line %d has an invalid or reserved name', $number + 1));
        }
        if (isset($seen[$key])) {
            throw new \InvalidArgumentException(sprintf('%s is defined twice', $key));
        }
        if (strlen($value) > 4096 || strpos($value, "\0") !== false) {
            throw new \InvalidArgumentException(sprintf('Value of %s is too long', $key));
        }
        $seen[$key] = true;
        $vars[] = ['key' => $key, 'value' => $value];
    }
    if (count($vars) > 100) {
        throw new \InvalidArgumentException('At most 100 variables are allowed');
    }
    return $vars;
}

function raw_response(string $contentType, string $body, int $status = 200): void
{
    $reason = [200 => 'OK', 400 => 'Bad Request', 403 => 'Forbidden', 404 => 'Not Found', 500 => 'Internal Server Error'][$status] ?? 'OK';
    echo "HTTP/1.1 {$status} {$reason}\r\n";
    echo "Content-Type: {$contentType}\r\n";
    echo "Cache-Control: no-store\r\n";
    echo "X-Content-Type-Options: nosniff\r\n";
    echo "\r\n";
    echo $body;
}
