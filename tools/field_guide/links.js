/* The addresses of the repositories. The page does not know its own account: on GitHub Pages
   (<account>.github.io/<repository>/) they are worked out from where it was opened, and
   anywhere else (a file on disk included) the footer keeps the names without links. */
function repoLinks(hostname, pathname) {
  const account = /^([a-z0-9-]+)\.github\.io$/i.exec(hostname);
  const repository = /^\/([\w.-]+)\//.exec(pathname);
  if (!account || !repository) return null;
  const app = `github.com/${account[1]}/${repository[1]}`, bench = `github.com/${account[1]}/mfg-doc-bench`;
  return {
    "repo-app": { href: `https://${app}`, text: app },
    "repo-bench": { href: `https://${bench}`, text: bench },
    "repo-video": { href: `https://${app}/releases/tag/v0.1.0` },
  };
}
for (const [id, { href, text }] of Object.entries(repoLinks(location.hostname, location.pathname) || {})) {
  const name = document.getElementById(id), link = document.createElement("a");
  link.href = href;
  link.textContent = text || name.textContent;
  name.replaceChildren(link);
}
