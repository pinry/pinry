const encoder = document.createElement('div');
function escapeHTML(text) {
  encoder.innerText = text;
  // Serialising a text node through innerHTML escapes &, < and > but NOT
  // quotes, so escape them too; otherwise a quote in the matched URL could
  // close the href attribute built below and inject event handlers.
  return encoder.innerHTML
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// Host and path must not contain quotes, whitespace or angle brackets, so a
// crafted description cannot break out of the href attribute.
const reURL = /https?:[/][/](?:www[.])?([^\s"'<>/]+)(?:[/]([.]?[^\s"'<>])+)?/g;
function niceLinks(text) {
  if (!text) return '';
  return escapeHTML(text).replace(
    reURL,
    '<a href="$&" target="_blank" rel="noopener noreferrer nofollow">$1</a>',
  );
}

export default niceLinks;
