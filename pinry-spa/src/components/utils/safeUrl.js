// Guard a user-supplied value used as a link href. The server now rejects
// non-http(s) schemes for a pin's url and referer, but older data may still
// carry a "javascript:" link, so neutralise it on render too. Browsers ignore
// ASCII whitespace and control characters inside a URL, so drop every char up
// to 0x20 before testing the scheme.
export default function safeUrl(url) {
  if (!url) return null;
  const cleaned = String(url)
    .split('')
    .filter(ch => ch.charCodeAt(0) > 0x20)
    .join('');
  // A value with an explicit scheme is only allowed if it is http(s); values
  // without a scheme (e.g. "example.com/x") are treated as relative links.
  if (/^[a-z][a-z0-9+.-]*:/i.test(cleaned) && !/^https?:/i.test(cleaned)) {
    return null;
  }
  return url;
}
