<?php

declare(strict_types=1);

namespace PyApps;

function open_page(string $base, string $csrf, string $title, bool $poll): void
{
    echo '<link rel="stylesheet" href="' . h($base) . '/images/pyapps.css">';
    echo '<div class="pyapps" id="pyapps" data-base="' . h($base) . '" data-poll="' . ($poll ? '1' : '0') . '">';
    echo '<div class="pa-head"><h2>' . h($title) . '</h2>';
    echo '<a class="pa-btn pa-light" href="' . h($base) . '/index.html">Overview</a></div>';
}

function close_page(string $base): void
{
    echo '</div>';
    echo '<script src="' . h($base) . '/images/pyapps.js"></script>';
}

function notices(?string $notice, ?string $error): void
{
    if ($notice !== null) {
        echo '<div class="pa-alert pa-alert-ok">' . h($notice) . '</div>';
    }
    if ($error !== null) {
        echo '<div class="pa-alert pa-alert-bad">' . h($error) . '</div>';
    }
}

function hidden(string $csrf, string $action, array $extra = []): string
{
    $out = '<input type="hidden" name="csrf" value="' . h($csrf) . '">';
    $out .= '<input type="hidden" name="action" value="' . h($action) . '">';
    foreach ($extra as $key => $value) {
        $out .= '<input type="hidden" name="' . h($key) . '" value="' . h($value) . '">';
    }
    return $out;
}

function action_button(string $url, string $csrf, string $action, array $extra, string $label, string $class = ''): string
{
    return '<form method="post" action="' . h($url) . '" class="pa-inline">' . hidden($csrf, $action, $extra)
        . '<button type="submit" class="pa-btn ' . h($class) . '">' . h($label) . '</button></form>';
}

function jobs_table(array $jobs, int $limit = 10): void
{
    echo '<div class="pa-card"><h3>Recent requests</h3>';
    if ($jobs === []) {
        echo '<p class="pa-muted">No requests yet.</p></div>';
        return;
    }
    echo '<table class="pa-table" id="pa-jobs"><thead><tr><th>When</th><th>Action</th><th>Target</th><th>Status</th><th>Message</th></tr></thead><tbody>';
    foreach (array_slice($jobs, 0, $limit) as $job) {
        echo '<tr data-job="' . h($job['id'] ?? '') . '">';
        echo '<td>' . h(ago((int) ($job['time'] ?? 0))) . '</td>';
        echo '<td>' . h($job['action'] ?? '') . '</td>';
        echo '<td>' . h($job['app'] ?? '') . '</td>';
        echo '<td>' . badge((string) ($job['status'] ?? ''), 'job') . '</td>';
        echo '<td class="pa-msg">' . h($job['message'] ?? '') . '</td>';
        echo '</tr>';
    }
    echo '</tbody></table></div>';
}

function has_active_jobs(array $jobs): bool
{
    foreach ($jobs as $job) {
        if (in_array($job['status'] ?? '', ['queued', 'running'], true)) {
            return true;
        }
    }
    return false;
}
