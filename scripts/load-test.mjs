// Measures real response times against a running API and writes the numbers as JSON.
// LOAD_URL, LOAD_REQUESTS, LOAD_CONCURRENCY, LOAD_TOKEN, LOAD_OUT
const url = process.env.LOAD_URL || 'http://127.0.0.1:3000/api/health';
const total = Number(process.env.LOAD_REQUESTS || 200);
const concurrency = Number(process.env.LOAD_CONCURRENCY || 10);
const token = process.env.LOAD_TOKEN || '';
const out = process.env.LOAD_OUT || 'load-results.json';

const samples = [];
let errors = 0;
let rateLimited = 0;
let next = 0;

async function worker() {
    while (next < total) {
        next++;
        const t = process.hrtime.bigint();
        try {
            const res = await fetch(url, { headers: token ? { authorization: `Bearer ${token}` } : {} });
            // A 429 is the app's own rate limiter doing its job, so it is counted apart from failures.
            if (res.status === 429) rateLimited++;
            else if (!res.ok) errors++;
            await res.text();
        } catch {
            errors++;
        }
        samples.push(Number(process.hrtime.bigint() - t) / 1e6);
    }
}

const started = Date.now();
await Promise.all(Array.from({ length: concurrency }, worker));
const sorted = samples.slice().sort((a, b) => a - b);
const at = (q) => Math.round((sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] || 0) * 10) / 10;
const result = {
    url,
    requests: total,
    concurrency,
    errors,
    rateLimited,
    errorRate: Math.round((errors / Math.max(1, total)) * 10000) / 100,
    p50Ms: at(0.5),
    p95Ms: at(0.95),
    p99Ms: at(0.99),
    maxMs: Math.round((sorted[sorted.length - 1] || 0) * 10) / 10,
    throughputRps: Math.round((total / Math.max(1, Date.now() - started)) * 1000 * 10) / 10,
    measuredAt: new Date().toISOString(),
};
const fs = await import('node:fs');
fs.writeFileSync(out, JSON.stringify(result, null, 2));
console.log(JSON.stringify(result));
if (result.p95Ms > Number(process.env.LOAD_P95_BUDGET_MS || 2000)) {
    console.error(`p95 ${result.p95Ms}ms is over the ${process.env.LOAD_P95_BUDGET_MS || 2000}ms budget`);
    process.exit(1);
}
