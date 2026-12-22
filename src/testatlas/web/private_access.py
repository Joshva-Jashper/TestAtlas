"""Request-only GitHub access fields shared by intake and saved private runs."""


def access_fields(*, intake=False):
    state = " hidden disabled" if intake else ""
    return (
        f"<fieldset data-private-access{state}><legend>Private repository access</legend>"
        "<p>Supply a GitHub token with read-only Contents access to this repository. "
        "The token is cleared when a request starts. Supply it again for each operation; "
        "it is separate from model keys and application test credentials.</p>"
        '<label for="github-token">GitHub token for this request</label>'
        '<input id="github-token" data-github-token type="password" autocomplete="off" '
        'spellcheck="false" minlength="20" maxlength="512" '
        r'pattern="[\x21-\x7e]{20,512}" required>'
        '<p><label><input data-private-consent type="checkbox" required> '
        "I authorize reading this private repository for this request.</label></p></fieldset>"
    )


def private_run_access(plan):
    if plan.repository_access != "private":
        return ""
    return (
        '<section class="panel" data-private-run><h2>Private repository</h2>'
        "<p>Source analysis, setup checks, browser inspection and immediate execution "
        "require a fresh GitHub token below. Cancellation and stored results do not. "
        "Private runs cannot use the background queue.</p>" + access_fields() + "</section>"
    )


SCRIPT = r"""window.testatlasTakePrivateAccess = () => {
  const fields = document.querySelector("[data-private-access]:not([disabled])");
  if (!fields) return {};
  const token = fields.querySelector("[data-github-token]");
  const consent = fields.querySelector("[data-private-consent]");
  if (!token.reportValidity() || !consent.reportValidity()) return null;
  const access = {github_token: token.value, allow_private_source: true};
  token.value = "";
  consent.checked = false;
  return access;
};
function clearPrivateAccess() {
  document.querySelectorAll("[data-github-token]").forEach(input => {
    input.value = "";
  });
  document.querySelectorAll("[data-private-consent]").forEach(input => input.checked = false);
}
window.addEventListener("pagehide", clearPrivateAccess);
window.addEventListener("pageshow", clearPrivateAccess);
"""
