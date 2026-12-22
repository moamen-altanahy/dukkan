// Turns the real test, coverage and load output into the file the Status page reads.
// Every number comes from a runner's own output or stays at zero. Nothing is typed by hand.
import { readFileSync, writeFileSync, existsSync } from 'node:fs';

const arg = (name, fallback) => {
    const i = process.argv.indexOf(`--${name}`);
    return i > -1 ? process.argv[i + 1] : fallback;
};
const readJson = (path) => (path && existsSync(path) ? JSON.parse(readFileSync(path, 'utf8')) : null);

const coverage = readJson(arg('coverage', 'coverage/coverage-summary.json'));
const tests = readJson(arg('tests', arg('jest', 'test-results.json')));
const load = readJson(arg('load', 'load-results.json'));
const e2eLog = arg('e2e-log', null);
const out = arg('out', 'status.json');
const whatsNewPath = arg('whats-new', 'docs/whats-new.json');

let e2ePassed = 0;
let e2eFailed = 0;
if (e2eLog && existsSync(e2eLog)) {
    const m = readFileSync(e2eLog, 'utf8').match(/RESULT:\s*(\d+)\s*passed,\s*(\d+)\s*failed/);
    if (m) {
        e2ePassed = Number(m[1]);
        e2eFailed = Number(m[2]);
    }
}

const unit = tests?.numPassedTests ?? tests?.passed ?? 0;
const unitFailed = tests?.numFailedTests ?? tests?.failed ?? 0;
const integration = tests?.integration ?? 0;
const whatsNew = readJson(whatsNewPath)?.items ?? [];

const status = {
    generated: true,
    generatedAt: new Date().toISOString(),
    commit: process.env.GITHUB_SHA || 'local',
    branch: process.env.GITHUB_REF_NAME || 'local',
    runId: process.env.GITHUB_RUN_ID || null,
    runUrl: process.env.GITHUB_RUN_ID
        ? `${process.env.GITHUB_SERVER_URL || 'https://github.com'}/${process.env.GITHUB_REPOSITORY}/actions/runs/${process.env.GITHUB_RUN_ID}`
        : null,
    tests: {
        unit,
        integration,
        e2e: e2ePassed,
        total: unit + integration + e2ePassed,
        passed: unit + integration + e2ePassed,
        failed: unitFailed + e2eFailed,
    },
    coverage: {
        statements: coverage?.total?.statements?.pct ?? 0,
        branches: coverage?.total?.branches?.pct ?? 0,
        functions: coverage?.total?.functions?.pct ?? 0,
        lines: coverage?.total?.lines?.pct ?? 0,
    },
    load: {
        p95Ms: load?.p95Ms ?? null,
        requests: load?.requests ?? 0,
        errors: load?.errors ?? 0,
        rateLimited: load?.rateLimited ?? 0,
    },
    whatsNew,
};


// Staging is a second deployment of this same code with its own database. Publish the URL and the
// health result read at report time, so "staging live" is a fact a stranger can check in this file
// instead of a sentence on a page.
const sections = readJson(arg('sections', 'status-sections.json')) || {};
const stagingCfg = sections.staging || {};
const stagingUrl = stagingCfg.url || null;
const staging = { url: stagingUrl, checkedAt: new Date().toISOString(), ok: false };
if (stagingUrl) {
    try {
        const r = await fetch(String(stagingUrl).replace(/\/$/, '') + '/health',
                              { signal: AbortSignal.timeout(8000) });
        const body = await r.json().catch(() => ({}));
        staging.ok = r.ok;
        staging.httpStatus = r.status;
        staging.commit = body.commit || null;
        staging.database = body.checks && body.checks.db ? (body.checks.db.engine || body.checks.db.ok) : null;
    } catch (e) {
        staging.error = String(e).slice(0, 120);
    }
}
staging.reason = stagingCfg.reason || null;
status.staging = staging;

writeFileSync(out, JSON.stringify(status, null, 2) + '\n');
console.log(`status written to ${out}: ${status.tests.total} tests, coverage lines ${status.coverage.lines}%`);
