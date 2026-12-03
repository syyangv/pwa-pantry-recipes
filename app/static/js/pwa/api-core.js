/* The shared API core: `ApiError` and `apiUrl` — the two things that must
 * never differ between PWAs.
 *
 * **Why this file exists.** Every app re-derived these, and they drifted. The
 * `apiUrl` guard in `pwa-pantry-recipes` matched `scheme://` only, so
 * `//evil.example/x` — a network-path reference (RFC 3986 §4.2) — passed and
 * was returned unchanged: a cross-origin URL built by the function whose job is
 * to prevent one, and one that would carry the CSRF token on the next mutation.
 * A backslash form (`/\evil.example`) is the same URL after WHATWG
 * special-scheme normalization.
 *
 * **What is deliberately NOT here.** `apiFetch`, the CSRF lifecycle, the
 * offline queue and the render cache stay per app: those semantics legitimately
 * differ (one app retries a `csrf_invalid` once and replays; another queues
 * intents and replays them from a page-owned outbox). Sharing them would be a
 * behaviour change disguised as de-duplication.
 *
 * **No DOM, no imports.** `node --test` imports this module directly, and a
 * classic-script consumer can compare its own copy against it behaviourally.
 *
 * Vendored by `scripts/vendor.py` from `syyangv/pwa-template`
 * (Request #477, Consolidation C).
 */

/** A rejection that carries the server's own words, not a paraphrase. */
export class ApiError extends Error {
  /**
   * Two call shapes, both already in the portfolio:
   *
   *   new ApiError({ status, code, message, requestId, data })   // module apps
   *   new ApiError(status, code, payload)                        // classic scripts
   *
   * The positional form is not a second implementation — it is the same
   * fields, read from the arguments the older call sites pass. `payload` is
   * kept as an alias of `data` for those callers.
   *
   * @param {number|object} [statusOrOptions]
   * @param {string} [code]
   * @param {object|null} [payload]
   */
  constructor(statusOrOptions = 0, code, payload) {
    const options =
      statusOrOptions !== null && typeof statusOrOptions === 'object'
        ? statusOrOptions
        : {
            status: statusOrOptions,
            code,
            /* The legacy rule, preserved exactly: this form's message IS the
             * code, and the server's own sentence stays on `data.message`. A
             * classic consumer renders `error.message` in several places, so
             * promoting the payload text here would silently change UI copy. */
            message: '',
            data: payload,
          };
    const status = Number.isFinite(options.status) ? options.status : 0;
    /* No code given: a status is the most useful thing to name, and 0 (a
     * transport failure with no response) has none. */
    const errorCode = options.code || (status ? `http_${status}` : 'request_failed');
    super(options.message || errorCode);
    this.name = 'ApiError';
    this.status = status;
    this.code = errorCode;
    this.requestId = options.requestId ?? null;
    this.data = options.data ?? null;
    /* The classic consumer's accessor. Same object, not a copy — a caller that
     * mutates one and reads the other must not see two answers. */
    this.payload = this.data;
  }

  /** 401/403 identity or CSRF rejections mean "who are you", not "try later". */
  get isAuth() {
    return (
      this.status === 401 ||
      this.code.startsWith('identity_') ||
      this.code === 'csrf_invalid'
    );
  }
}

const SCHEME_RE = /^[a-z][a-z0-9+.\-]*:/i;

/**
 * Turn an API path into a same-origin URL, or refuse.
 *
 * Accepts `/api/recipes` and `recipes` (prefixed with `/api/`). Rejects
 * anything that would leave the origin: an absolute URL, any scheme, a
 * protocol-relative `//host` path, and the backslash spellings the URL parser
 * normalizes into one.
 *
 * @param {unknown} path
 * @returns {string}
 */
export function apiUrl(path) {
  if (typeof path !== 'string' || path === '') {
    throw new TypeError('apiUrl requires a path');
  }
  // `scheme:` covers http(s)://, javascript:, data:, and the rest. The
  // backslash fold is for the *check* only: WHATWG treats `\` as `/` for
  // special schemes, so `/\evil.example` is `//evil.example` once parsed.
  const probe = path.replace(/\\/g, '/');
  if (SCHEME_RE.test(path) || probe.startsWith('//')) {
    throw new ApiError({
      code: 'external_url_rejected',
      message: 'external URLs are not allowed',
    });
  }
  return path.startsWith('/') ? path : `/api/${path}`;
}
