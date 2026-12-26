<?php

// SPDX-License-Identifier: MIT
// SPDX-FileCopyrightText: Lufox Digital GmbH

/*
 * Prints the frontend middlewares of a Configuration/RequestMiddlewares.php
 * whose anchors move TYPO3's eID handler in front of the site resolver, each
 * with a tab and the anchor at the eID handler that does it.
 *
 * The file belongs to the checked extension, so it is read as tokens and never
 * executed. Exits with a failure when it cannot be read or parsed, or when a key
 * or an anchor of the frontend stack is anything but a string literal.
 */

declare(strict_types=1);

const EID = 'typo3/cms-frontend/eid';
const SITE = 'typo3/cms-frontend/site';
// All but the first run after the site resolver, so an anchor behind them keeps
// the order.
const AFTER_SITE = [
    SITE,
    'typo3/cms-core/request-token-middleware',
    'typo3/cms-frontend/backend-user-authentication',
    'typo3/cms-frontend/base-redirect-resolver',
    'typo3/cms-frontend/static-route-resolver',
    'typo3/cms-frontend/csp-report',
];

$code = file_get_contents($argv[1]);
if ($code === false) {
    exit(1);
}
$tokens = array_values(array_filter(
    PhpToken::tokenize($code, TOKEN_PARSE),
    static fn(PhpToken $token): bool => !$token->isIgnorable(),
));
$path = [];
$key = '';
$anchors = [];
foreach ($tokens as $index => $token) {
    if ((in_array('frontend', $path, true) || $key === 'frontend')
        && !in_array($key, ['target', 'disabled'], true)
        && !$token->is(['[', ']', '(', ')', ',', T_ARRAY, T_DOUBLE_ARROW, T_CONSTANT_ENCAPSED_STRING])
    ) {
        exit(1);
    }
    if ($token->is(['[', '('])) {
        $path[] = $key;
        $key = '';
    } elseif ($token->is([']', ')'])) {
        array_pop($path);
        $key = '';
    } elseif ($token->is(',')) {
        $key = '';
    } elseif ($token->is(T_CONSTANT_ENCAPSED_STRING)) {
        $value = substr($token->text, 1, -1);
        if (($tokens[$index + 1] ?? null)?->is(T_DOUBLE_ARROW)) {
            $key = $value;
            continue;
        }
        [$stack, $identifier, $direction] = array_slice(['', '', '', ...$path], -3);
        if ($stack === 'frontend' && in_array($direction, ['before', 'after'], true)) {
            $anchors[$identifier][$direction][] = $value;
        }
    }
}
foreach ($anchors as $identifier => $anchor) {
    $before = $anchor['before'] ?? [];
    $after = $anchor['after'] ?? [];
    $pullsEid = in_array(EID, $before, true)
        && !in_array(SITE, $before, true)
        && array_intersect(AFTER_SITE, $after) === [];
    $pushesSite = in_array(EID, $after, true) && in_array(SITE, $before, true);
    if ($pullsEid || $pushesSite) {
        echo $identifier, "\t", $pullsEid ? 'before-eid' : 'after-eid', PHP_EOL;
    }
}
